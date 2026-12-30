import struct
import unittest
from pathlib import Path

from chunfeng_m5.desktop import parse_hotkey

WEB = Path(__file__).resolve().parents[1] / "chunfeng_m5" / "web"


class AssetTests(unittest.TestCase):
    def test_ui_files_and_no_external_cdn(self):
        index = (WEB / "index.html").read_text(encoding="utf-8")
        css = (WEB / "styles.css").read_text(encoding="utf-8")
        js = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("http://", css)
        self.assertNotIn("https://", css)
        for text in (index, css, js):
            self.assertNotIn("cdn", text.lower())
        self.assertNotIn('src="http', index)
        self.assertNotIn('href="http', index)
        self.assertNotIn("cdn", js.lower())
        for marker in (
            "stopBtn",
            "deviceDrawer",
            "debugModal",
            "settingsModal",
            "ageGate",
            "pairGate",
            "pairCodeInput",
            "pairError",
            "pairSubmit",
            "shareSettingsSection",
            "shareUrl",
            "shareCode",
            "shareDisabledNote",
            "messages",
            "chatForm",
            "micBtn",
            "voiceHint",
            "themePresets",
            "themeAccent",
            "themeBg",
            "themeText",
            "themeReset",
            "setModelProvider",
            "brainLocalConfig",
            "brainSurfcoreNotice",
            "setModelBaseUrlSelect",
            "setModelNameSelect",
            "setScreenVisionProvider",
            "setScreenVisionUrlSelect",
            "setScreenVisionModelSelect",
            "screenCropLayer",
            "screenCropBox",
            "screenCropHint",
            "screenConfirmBtn",
            "clearModelKeyBtn",
            "setPersonaName",
            "setPersonaCard",
            "setMemoryCard",
            "savePersonaBtn",
            "resetPersonaBtn",
            "memoryOpen",
            "memoryModal",
            "memorySource",
            "memorySurfcore",
            "memoryList",
            "saveMemoryCardBtn",
            "resetMemoryCardBtn",
            "clearHistoryBtn",
            "memoryImportBtn",
            "memoryImportHint",
            "memoryImportStatus",
        ):
            self.assertIn(f'id="{marker}"', index)
        for marker in (
            "renderMemoryContext",
            "/api/memories/update",
            "/api/history/clear",
            "/api/memory/import-conversation",
            "/api/auth/status",
            "/api/auth/pair",
            "/api/share/info",
            "checkAuthGate",
            "loadShareInfo",
            "SCREEN_VISION_PRESETS",
            "syncScreenPresetForm",
            "screenCropValid",
            "beginScreenCrop",
            "drawImage(video, sx, sy, sw, sh",
            "brainLocalConfig",
            "brainSurfcoreNotice",
        ):
            self.assertIn(marker, js)
        self.assertNotIn("visibilitychange", js)
        self.assertNotIn("document.hidden", js)
        self.assertIn("screen-crop-layer", css)
        self.assertIn("screen-crop-box", css)
        self.assertIn("pair-input", css)
        self.assertIn("auth-locked", css)
        self.assertIn("aria-live", index)
        self.assertIn("font-display", css)
        self.assertIn('rel="icon"', index)
        self.assertIn("icon-spring.svg", index)
        self.assertIn("icon-spring.ico", index)
        for name in ("icon-spring.svg", "icon-spring.ico", "icon-spring-192.png", "icon-spring-256.png"):
            self.assertTrue((WEB / "assets" / name).is_file(), name)
        for marker in (
            "guideOpen",
            "safetyStrip",
            "safetyDeviceText",
            "safetyCapsText",
            "safetyStopText",
            "readinessBanner",
            "readinessTitle",
            "readinessHint",
            "readinessAction",
            "welcomeModal",
            "welcomeCloseBtn",
            "chatStoppedReason",
            "deviceIssueBox",
            "drawerFoundDevices",
        ):
            self.assertIn(marker, index)
        self.assertIn("renderReadiness", js)
        self.assertIn("renderStoppedControls", js)
        self.assertIn("isDeviceConnected", js)
        self.assertIn('stateValue === "stopped" && connected', js)
        self.assertIn("renderSafetyStrip", js)
        self.assertIn("maybeShowWelcome", js)
        self.assertIn("chunfeng_welcome_v1", js)
        self.assertIn("describeDeviceIssue", js)
        self.assertIn("renderFoundDevices", js)
        self.assertNotIn("setScreenSkipGuard", index)
        self.assertNotIn("setScreenGuardProvider", index)
        self.assertNotIn("SCREEN_GUARD_PRESETS", js)
        self.assertIn("SpeechRecognition", js)
        self.assertIn("applyTheme", js)
        self.assertIn("contrastRatio", js)
        self.assertIn("mic-btn", css)
        self.assertIn("theme-chip", css)
        self.assertNotIn("cooldownLine", index)
        self.assertNotIn("cooldownUntil", js)

    def test_chat_input_autosizes_and_wraps(self):
        index = (WEB / "index.html").read_text(encoding="utf-8")
        css = (WEB / "styles.css").read_text(encoding="utf-8")
        js = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn('<textarea id="chatInput" rows="1"', index)
        self.assertIn(".composer textarea", css)
        self.assertIn("resize: none", css)
        self.assertIn("resizeChatInput", js)
        self.assertIn('!ev.shiftKey && !ev.isComposing', js)

    def test_portraits_are_three_by_four_png(self):
        for name in ("neutral", "soft", "tsun", "concerned"):
            path = WEB / "assets" / "portraits" / f"{name}.png"
            self.assertTrue(path.is_file(), name)
            data = path.read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            width, height = struct.unpack(">II", data[16:24])
            self.assertEqual((width, height), (600, 800))
            self.assertLess(path.stat().st_size, 200_000)

    def test_hotkey_parsing(self):
        mods, vk = parse_hotkey("Ctrl+Alt+S")
        self.assertTrue(mods & 0x0002)
        self.assertTrue(mods & 0x0001)
        self.assertEqual(vk, ord("S"))
        mods2, vk2 = parse_hotkey("shift+F12")
        self.assertTrue(mods2 & 0x0004)
        self.assertEqual(vk2, 0x7B)
        with self.assertRaises(ValueError):
            parse_hotkey("Ctrl+Alt")
        with self.assertRaises(ValueError):
            parse_hotkey("Hyper+X")

    def test_shortcut_installer_scripts_exist(self):
        root = WEB.parents[1]
        installer = root / "安装桌面快捷方式.bat"
        shortcut_script = root / "tools" / "create_desktop_shortcut.ps1"
        launcher = root / "启动春风.bat"
        self.assertTrue(installer.is_file())
        self.assertTrue(shortcut_script.is_file())
        self.assertTrue(launcher.is_file())
        installer_text = installer.read_text(encoding="utf-8")
        script_text = shortcut_script.read_text(encoding="utf-8")
        launcher_text = launcher.read_text(encoding="utf-8")
        self.assertIn("create_desktop_shortcut.ps1", installer_text)
        self.assertIn("WScript.Shell", script_text)
        self.assertIn("0x542F", script_text)
        self.assertIn("createshortcut", script_text.lower())
        self.assertIn("icon-spring.ico", script_text)
        self.assertIn("start_chunfeng.py", launcher_text)


if __name__ == "__main__":
    unittest.main()
