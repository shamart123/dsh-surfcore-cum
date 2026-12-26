/* 设备后端渲染与脱敏诊断导出（从 app.js 拆出的设备工具模块）。
 * 通过 window.__cf 复用 app.js 的 $ 与 toast，避免重复实现。 */
(function () {
  "use strict";

  const BACKEND_GUIDES = {
    mock: "Mock 只用于本机界面与流程演示，不会访问真实硬件。",
    intiface: "请先手动启动 Intiface Central（默认 ws://127.0.0.1:12345），再点「扫描设备」。本软件不会自动安装或拉起它；未启动时这里会提示连接失败。",
    "dk-ptpro": "DK-PTPRO 走本机蓝牙直连：需要安装 bleak 并打开系统蓝牙；设备要在开机后 5 分钟广播窗口内，且没有被手机或其他程序占用。",
  };

  function renderDeviceBackends(data) {
    const $ = window.__cf.$;
    const backend = data.device_backend || "mock";
    const backendSelect = $("setDeviceBackend");
    const backends = data.device_backends || {
      mock: "Mock 虚拟设备",
      intiface: "Intiface Central（通用）",
      "dk-ptpro": "DK-PTPRO 直连（本机蓝牙）",
    };
    backendSelect.innerHTML = "";
    for (const [value, label] of Object.entries(backends)) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      backendSelect.appendChild(option);
    }
    if (!backends[backend]) {
      const option = document.createElement("option");
      option.value = backend;
      option.textContent = backend;
      backendSelect.appendChild(option);
    }
    backendSelect.value = backend;
    $("deviceGuide").textContent =
      BACKEND_GUIDES[backend] ||
      "本地自定义适配器：请查看项目 custom_adapters/ 与 ADAPTER-GUIDE.md；适配器文件由你信任的来源提供。";
  }

  async function exportDeviceDiagnostics() {
    const toast = window.__cf.toast;
    try {
      const response = await fetch("/api/device/diagnostics");
      if (!response.ok) throw new Error(`导出失败（HTTP ${response.status}）`);
      const payload = await response.json();
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
      link.href = url;
      link.download = `chunfeng-device-diagnostics-${stamp}.json`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast("诊断信息已导出（已脱敏）");
    } catch (error) {
      toast(error.message || "导出诊断信息失败", "error");
    }
  }

  window.ChunfengDeviceTools = { renderDeviceBackends, exportDeviceDiagnostics };
})();
