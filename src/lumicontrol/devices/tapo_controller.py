"""Local control of a Tapo light strip (L900) through python-kasa."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from kasa import Credentials, Device, DeviceConfig, Discover, Module
from kasa.deviceconfig import DeviceConnectionParameters
from kasa.exceptions import AuthenticationError, KasaException, UnsupportedDeviceError, UnsupportedEncryptionError
from kasa.interfaces.light import LightState

from ..core.color import hsv_to_rgb, kelvin_to_rgb, rgb_to_hsv
from ..core.lighting_state import Capabilities, DeviceInfo, Group, Reading, Support, Target
from ..core.settings_manager import Settings
from .base_device import Adapter, AuthenticationFailed, DeviceError, NotConfigured

log = logging.getLogger(__name__)
THIRD_PARTY_HINT = ("Zkontrolujte e-mail a heslo účtu Tapo. Pokud jsou správné, může být v aplikaci Tapo vypnutá volba "
                    "„Kompatibilita s produkty třetích stran“ (Já → Služby třetích stran, dříve Tapo Lab).")
ENCRYPTION_HINT = ("Pásek používá nové zabezpečení ({scheme}), které LumiControl zatím neumí. Heslem to není, k jeho ověření "
                   "nedošlo. V aplikaci Tapo (telefon na stejné Wi-Fi jako pásek) vypněte a znovu zapněte "
                   "„Kompatibilitu s produkty třetích stran“. Připojení se pak zkusí samo.")


@dataclass(frozen=True)
class FoundDevice:
    host: str
    model: str
    supported: bool


async def discover_devices(timeout: int = 5) -> list[FoundDevice]:
    """Broadcast discovery on the local network. Only run on user request."""
    unsupported: list[FoundDevice] = []

    async def on_unsupported(error: UnsupportedDeviceError) -> None:
        if error.host:
            result = error.discovery_result or {}
            model = result.get("device_model") if isinstance(result, dict) else None
            unsupported.append(FoundDevice(error.host, str(model or "Neznámý model"), False))

    try:
        found = await Discover.discover(discovery_timeout=timeout, on_unsupported=on_unsupported)
    except (KasaException, OSError) as error:
        raise DeviceError("Vyhledávání v síti selhalo. Zkontrolujte připojení k síti nebo zadejte IP adresu ručně.") from error
    devices = [FoundDevice(host, device.model or "Neznámý model", True) for host, device in found.items()]
    for device in found.values():
        await device.disconnect()
    return sorted(devices, key=lambda d: d.host) + unsupported


class TapoAdapter(Adapter):
    name = "Tapo"
    min_interval = 0.15        # the strip handles only a few requests per second
    frame_interval = 1.0       # effects are meant to be slow, the strip gets one colour a second
    retry_initial = 2.0
    retry_max = 120.0
    reapply_on_reconnect = False

    def __init__(self, settings: Callable[[], Settings], credentials: Callable[[], tuple[str, str] | None],
                 save_settings: Callable[[], None]) -> None:
        self._settings = settings
        self._credentials = credentials
        self._save_settings = save_settings
        self._device: Any = None

    @property
    def groups(self) -> tuple[Group, ...]:
        return (Group.TAPO,)

    @property
    def poll_interval(self) -> float:  # type: ignore[override]
        return float(self._settings().tapo_poll_seconds)

    # -- connection ---------------------------------------------------------------
    async def connect(self) -> list[DeviceInfo]:
        settings = self._settings()
        if not settings.tapo_enabled or not settings.tapo_host:
            raise NotConfigured("LED pásek zatím není nastavený.")
        stored = self._credentials()
        if stored is None:
            raise AuthenticationFailed("Přihlaste se k účtu Tapo v nastavení.")
        credentials = Credentials(*stored)
        await self.close()
        try:
            device = await self._open(settings, credentials)
            self._device = device
            await device.update()
        except Exception as error:
            raise self._translate(error) from error
        self._remember(settings, device)
        return [self._describe(device)]

    async def _open(self, settings: Settings, credentials: Credentials) -> Any:
        """Connect directly with remembered parameters, else ask the device."""
        if settings.tapo_connection:
            try:
                parameters = DeviceConnectionParameters.from_dict(settings.tapo_connection)
                return await Device.connect(config=DeviceConfig(
                    settings.tapo_host, timeout=5, credentials=credentials, connection_type=parameters))
            except AuthenticationError:
                raise
            except Exception as error:
                log.debug("Direct Tapo connection failed (%s), using discovery", type(error).__name__)
        device = await Discover.discover_single(settings.tapo_host, credentials=credentials, discovery_timeout=5, timeout=5)
        if device is None:
            raise DeviceError("Na zadané adrese není podporované zařízení Tapo.")
        return device

    def _remember(self, settings: Settings, device: Any) -> None:
        raw = device.config.connection_type.to_dict()
        safe = {k: raw[k] for k in ("device_family", "encryption_type", "login_version", "https", "http_port")
                if raw.get(k) is not None}
        if safe != settings.tapo_connection:
            settings.tapo_connection = safe
            self._save_settings()

    @staticmethod
    def _translate(error: Exception) -> DeviceError:
        """Czech messages without any detail that could contain secrets."""
        if isinstance(error, DeviceError):
            return error
        if isinstance(error, AuthenticationError):
            return AuthenticationFailed("Přihlášení k pásku se nezdařilo. " + THIRD_PARTY_HINT)
        if isinstance(error, UnsupportedEncryptionError):
            # Raised by discovery before any login, so retrying cannot lock the account.
            scheme = error.encryption_type if str(error.encryption_type).isalnum() else "neznámé"
            log.info("Tapo device requires unsupported encryption %s", scheme)
            return DeviceError(ENCRYPTION_HINT.format(scheme=scheme))
        if isinstance(error, UnsupportedDeviceError):
            return DeviceError("Toto zařízení knihovna python-kasa nepodporuje.")
        if isinstance(error, (KasaException, OSError, TimeoutError)):
            return DeviceError("LED pásek neodpovídá. Zkontrolujte napájení, Wi-Fi a IP adresu.")
        log.warning("Unexpected Tapo error: %s", type(error).__name__)
        return DeviceError("Neočekávaná chyba při komunikaci s páskem.")

    def _light(self) -> Any:
        light = self._device.modules.get(Module.Light) if self._device else None
        if light is None:
            raise DeviceError("Zařízení není světlo nebo není připojené.")
        return light

    def _describe(self, device: Any) -> DeviceInfo:
        light = self._light()
        color, brightness = light.has_feature("hsv"), light.has_feature("brightness")
        return DeviceInfo(
            "tapo", device.alias or device.model or "Tapo", Group.TAPO, "TP-Link", "Wi-Fi (místní síť)", "python-kasa",
            caps=Capabilities(color=color, brightness=brightness, native_brightness=brightness),
            support=Support.FULL if color and brightness else Support.PARTIAL,
            note=f"Model {device.model}. Pásek se ovládá jako celek.")

    # -- state ------------------------------------------------------------------------
    async def apply(self, targets: Mapping[Group, Target]) -> None:
        target = targets.get(Group.TAPO)
        if target is None:
            return
        light = self._light()
        try:
            if not target.lit:
                await light.set_state(LightState(light_on=False))
                return
            effect = self._device.modules.get(Module.LightEffect)
            if effect is not None and effect.effect != effect.LIGHT_EFFECTS_OFF:
                await effect.set_effect(effect.LIGHT_EFFECTS_OFF)
                await self._device.update()
            hue, saturation, value = rgb_to_hsv(target.color)
            state = LightState(light_on=True)
            if light.has_feature("brightness"):
                state.brightness = max(1, round(target.brightness * value / 100))
            if light.has_feature("hsv"):
                # color_temp=0 is required, otherwise it takes precedence over hue
                state.hue, state.saturation, state.color_temp = round(hue) % 360, round(saturation), 0
            await light.set_state(state)     # one request, so no intermediate colour
        except Exception as error:
            raise self._translate(error) from error

    async def read(self) -> dict[Group, Reading]:
        try:
            await self._device.update()
            light = self._light()
            if not self._device.is_on:
                return {Group.TAPO: Reading(False, None, None)}
            brightness = light.brightness if light.has_feature("brightness") else None
            color = None
            if light.has_feature("color_temp") and light.color_temp:
                color = kelvin_to_rgb(light.color_temp)
            elif light.has_feature("hsv"):
                hsv = light.hsv
                color = hsv_to_rgb(hsv.hue, hsv.saturation)
            effect = self._device.modules.get(Module.LightEffect)
            if effect is not None and effect.effect != effect.LIGHT_EFFECTS_OFF:
                return {Group.TAPO: Reading(True, None, None, "Na pásku běží efekt z aplikace Tapo.")}
            return {Group.TAPO: Reading(True, color, brightness)}
        except Exception as error:
            raise self._translate(error) from error

    async def close(self) -> None:
        device, self._device = self._device, None
        if device is not None:
            await asyncio.wait_for(device.disconnect(), 2)
