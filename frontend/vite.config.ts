import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

const DEV_PORT = 5173;

/**
 * In code-server / Coder the dev server is reached through a path-prefixed proxy
 * (VSCODE_PROXY_URI, e.g. https://host/@user/ws.agent/apps/code-server/proxy/{{port}}/).
 * Returns the public host and path prefix for the dev server, or null when not proxied.
 */
function codeServerProxy(port: number): { host: string; origin: string; base: string } | null {
  const uri = process.env.VSCODE_PROXY_URI;
  if (!uri) return null;
  const url = new URL(uri.replace("{{port}}", String(port)));
  return { host: url.hostname, origin: url.origin, base: url.pathname.replace(/\/?$/, "/") };
}

/**
 * The proxy strips some or all of the path prefix before the request reaches Vite. Put it back so
 * Vite's `base` handling matches, and send API calls to the plain `/api` path the proxy below expects.
 */
function restoreProxyPrefix(base: string): Plugin {
  return {
    name: "restore-proxy-prefix",
    configureServer(server) {
      server.middlewares.use((req, _res, next) => {
        const url = req.url ?? "/";
        if (url.startsWith(`${base}api/`)) req.url = url.slice(base.length - 1);
        else if (!url.startsWith(base) && !url.startsWith("/api/")) req.url = base + url.replace(/^\//, "");
        next();
      });
    },
  };
}

/** Prints the URL to open in the browser; the VS Code launch config watches for this line. */
function printOpenUrl(url: string | null): Plugin {
  return {
    name: "print-open-url",
    configureServer(server) {
      server.httpServer?.once("listening", () => {
        setTimeout(() => server.config.logger.info(`  ➜  Open:    ${url ?? server.resolvedUrls?.local[0]}`));
      });
    },
  };
}

export default defineConfig(({ command }) => {
  const proxied = command === "serve" ? codeServerProxy(DEV_PORT) : null;
  return {
    // base: "./" keeps asset URLs relative so the built app works behind Home Assistant ingress.
    base: proxied?.base ?? "./",
    plugins: [
      react(),
      printOpenUrl(proxied ? proxied.origin + proxied.base : null),
      ...(proxied ? [restoreProxyPrefix(proxied.base)] : []),
    ],
    build: { chunkSizeWarningLimit: 1500 },
    server: {
      port: DEV_PORT,
      strictPort: true,
      proxy: { "/api": "http://localhost:8000" },
      ...(proxied && {
        allowedHosts: [proxied.host],
        hmr: { protocol: "wss", clientPort: 443 },
      }),
    },
  };
});
