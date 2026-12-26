/**
 * 春风·伴侣 — DSH Client 入口。
 * 只在侧边栏底部放一个入口；春风自己的界面仍在独立网页里。
 */
window.__ModuleLoader__.load({
  id: "dsh-chunfeng",
  factory(require) {
    const React = require("react");
    const h = React.createElement;

    function ChunfengEntry(props) {
      const wide = Boolean(props && props.wide);
      const label = "打开春风·伴侣";
      return h(
        "a",
        {
          href: props && props.href ? props.href : "http://127.0.0.1:8765/",
          target: "_blank",
          rel: "noopener noreferrer",
          title: label,
          "aria-label": label,
          style: {
            display: "inline-flex",
            alignItems: "center",
            justifyContent: wide ? "flex-start" : "center",
            gap: wide ? "8px" : "0",
            boxSizing: "border-box",
            width: wide ? "100%" : "36px",
            minHeight: "34px",
            padding: wide ? "6px 10px" : "6px",
            borderRadius: "9px",
            color: "inherit",
            textDecoration: "none",
            fontSize: "13px",
            lineHeight: "1.2",
            whiteSpace: "nowrap",
            opacity: 0.92,
          },
        },
        h(
          "span",
          {
            "aria-hidden": "true",
            style: {
              display: "inline-grid",
              placeItems: "center",
              flex: "0 0 auto",
              width: "20px",
              height: "20px",
              borderRadius: "6px",
              background: "#d95f43",
              color: "#fff8ef",
              fontSize: "12px",
              fontWeight: 700,
              lineHeight: "1",
              boxShadow: "inset 0 0 0 1px rgba(255,255,255,.18)",
            },
          },
          "春",
        ),
        wide ? h("span", { style: { overflow: "hidden", textOverflow: "ellipsis" } }, "春风") : null,
      );
    }

    return {
      inject: ["slots"],
      apply(ctx) {
        let href = "http://127.0.0.1:8765/";
        try {
          const raw = ctx && ctx.config && typeof ctx.config.get === "function"
            ? ctx.config.get()
            : (ctx && ctx.config) || {};
          const port = Number(raw && raw.port);
          if (Number.isInteger(port) && port > 0 && port < 65536) {
            href = "http://127.0.0.1:" + port + "/";
          }
        } catch (e) {
          // 无法读取插件配置时退回默认端口。
        }
        ctx.slots.inject("sidebar.footer.action", () =>
          ctx.slots.register(
            {
              name: "sidebar.footer.action",
              id: "chunfeng-open",
              order: 10,
              label: "春风",
            },
            (props) => h(ChunfengEntry, { ...(props || {}), href }),
          ),
        );
      },
    };
  },
});
