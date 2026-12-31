import hashlib
import io
import urllib.error
import zipfile

import pytest

from lumicontrol.services import updater
from lumicontrol.services.updater import ENTRIES, EXE, LIBRARIES, UpdateError

NAME = "LumiControl-9.0.0-win64.zip"
URL = f"{updater.DOWNLOADS}v9.0.0/{NAME}"


def package(names=("LumiControl/LumiControl.exe", "LumiControl/_internal/a.dll")):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name in names:
            archive.writestr(name, "new")
    return data.getvalue()


def answer(content=b"x", **changes):
    asset = {"name": NAME, "size": len(content), "digest": "sha256:" + hashlib.sha256(content).hexdigest(),
             "browser_download_url": URL}
    return {"tag_name": "v9.0.0", "assets": [{**asset, **changes}]}


def installed(folder):
    (folder / LIBRARIES).mkdir(parents=True)
    for path in (folder / EXE, folder / LIBRARIES / "a.dll", folder / LIBRARIES / "only-old.dll", folder / "mine.txt"):
        path.write_text("old")
    return folder


def test_only_newer_versions_are_offered():
    assert updater.parse_release(answer(), "1.10.0").version == "9.0.0"
    assert updater.parse_release(answer(), "9.0.0") is None and updater.parse_release(answer(), "10.0.0") is None


@pytest.mark.parametrize("data", [
    None, {}, {"tag_name": "latest"}, {"tag_name": "v9.0.0", "assets": []}, answer(digest=None), answer(digest="md5:1"),
    answer(size=0), answer(size=updater.MAX_SIZE + 1), answer(browser_download_url="https://example.com/" + NAME)])
def test_suspicious_answers_are_refused(data):
    with pytest.raises(UpdateError):
        updater.parse_release(data, "1.0.0")


def test_download_is_verified_and_unpacked(monkeypatch):
    content, seen = package(), []
    release = updater.parse_release(answer(content), "1.0.0")
    monkeypatch.setattr(updater, "_open", lambda url: io.BytesIO(content))
    folder = updater.download(release, seen.append)
    assert (folder / EXE).read_text() == "new" and seen[-1] == 100
    for damaged in (content[:-1], content + b"x", bytes(len(content))):
        monkeypatch.setattr(updater, "_open", lambda url, data=damaged: io.BytesIO(data))
        with pytest.raises(UpdateError):
            updater.download(release, seen.append)
        assert not updater.work_dir().exists()


@pytest.mark.parametrize("extra", ["LumiControl/../../evil.exe", "/LumiControl/_internal/x", "other/x", "LumiControl/x.bat",
                                   "LumiControl/_internal/C:/x"])
def test_unexpected_files_in_package(tmp_path, extra):
    (tmp_path / "a.zip").write_bytes(package(("LumiControl/LumiControl.exe", "LumiControl/_internal/a.dll", extra)))
    with pytest.raises(UpdateError):
        updater.unpack(tmp_path / "a.zip", tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_offline_and_insecure_redirect(monkeypatch):
    def fail(_url):
        raise urllib.error.URLError("offline")
    monkeypatch.setattr(updater, "_open", fail)
    with pytest.raises(UpdateError):
        updater.check()
    with pytest.raises(UpdateError):
        updater._HttpsOnly().redirect_request(None, None, 302, "", {}, "http://example.com/a.zip")


def test_swap_keeps_other_files(tmp_path):
    target = installed(tmp_path / "app")
    (tmp_path / "a.zip").write_bytes(package())
    updater.unpack(tmp_path / "a.zip", tmp_path / "new")
    updater.swap(tmp_path / "new" / "LumiControl", target)
    assert (target / EXE).read_text() == (target / LIBRARIES / "a.dll").read_text() == "new"
    assert not (target / LIBRARIES / "only-old.dll").exists() and (target / "mine.txt").read_text() == "old"


def test_failed_swap_restores_the_old_version(tmp_path):
    target = installed(tmp_path / "app")
    (tmp_path / "a.zip").write_bytes(package())
    updater.unpack(tmp_path / "a.zip", tmp_path / "new")
    with open(target / LIBRARIES / "a.dll"):       # in use, so Windows refuses to move the folder
        with pytest.raises(OSError):
            updater.swap(tmp_path / "new" / "LumiControl", target, attempts=2)
    assert sorted(p.name for p in target.iterdir()) == sorted([*ENTRIES, "mine.txt"])
    assert (target / EXE).read_text() == (target / LIBRARIES / "only-old.dll").read_text() == "old"


def test_source_checkout_cannot_be_updated():
    with pytest.raises(UpdateError):
        updater.install_dir()
