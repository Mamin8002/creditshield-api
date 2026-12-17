import http from 'node:http';
import https from 'node:https';
import { createReadStream } from 'node:fs';
import { stat, readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.PORT || 8080);
const HOST = process.env.HOST || '127.0.0.1';
const API_ORIGIN_VALUE = process.env.API_ORIGIN;
if (!API_ORIGIN_VALUE) throw new Error('API_ORIGIN must be configured for the CreditShield backend service.');
const API_ORIGIN = new URL(API_ORIGIN_VALUE);
if (!['http:', 'https:'].includes(API_ORIGIN.protocol)) throw new Error('API_ORIGIN must use HTTP or HTTPS.');
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.webp': 'image/webp',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.ttf': 'font/ttf',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.txt': 'text/plain; charset=utf-8',
  '.cjs': 'text/javascript; charset=utf-8'
};
const PRIVATE_STATIC_SEGMENTS = new Set(['CreditShield', 'screenshots', 'example']);
const PRIVATE_STATIC_FILES = new Set(['README.md', 'CHECKLIST-RESULTS.md', 'preview.html', 'package.zip']);
const ROUTABLE_STATIC_HTML = new Set([
  '/agent-deliverables/02-login/page.html',
  '/agent-deliverables/05-request-history/page.html'
]);

function send(res, status, body, type = 'text/plain; charset=utf-8') {
  res.writeHead(status, { 'Content-Type': type, 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' });
  res.end(body);
}

const server = http.createServer(async (req, res) => {
  if ((req.url || '').startsWith('/api/') || (req.url || '').startsWith('/_site/') || (req.url || '').startsWith('/_admin/')) {
    const headers = { ...req.headers };
    delete headers.host;
    delete headers.connection;
    if (req.headers.host) headers['x-forwarded-host'] = req.headers.host;
    else delete headers['x-forwarded-host'];
    // Altare Tunnels terminate public TLS before forwarding HTTP to this
    // loopback-only process. Preserve HTTPS for the public tunnel host so the
    // backend sees the browser's real external scheme.
    const requestHost = String(req.headers.host || '').split(':')[0].toLowerCase();
    const incomingProto = String(req.headers['x-forwarded-proto'] || '').split(',')[0].trim().toLowerCase();
    headers['x-forwarded-proto'] = requestHost.endsWith('.go.altare.global')
      ? 'https'
      : (incomingProto === 'https' ? 'https' : 'http');
    headers['x-forwarded-for'] = req.socket.remoteAddress || '';
    const transport = API_ORIGIN.protocol === 'https:' ? https : http;
    const upstream = transport.request({
      protocol: API_ORIGIN.protocol,
      hostname: API_ORIGIN.hostname,
      port: API_ORIGIN.port || (API_ORIGIN.protocol === 'https:' ? 443 : 80),
      method: req.method,
      path: req.url,
      headers
    }, (upstreamResponse) => {
      res.writeHead(upstreamResponse.statusCode || 502, upstreamResponse.headers);
      upstreamResponse.pipe(res);
    });
    upstream.on('error', () => {
      if (!res.headersSent) send(res, 502, 'CreditShield API is unavailable.');
      else res.destroy();
    });
    req.pipe(upstream);
    return;
  }

  if (!['GET', 'HEAD'].includes(req.method || 'GET')) return send(res, 405, 'Method Not Allowed');
  let pathname;
  try { pathname = decodeURIComponent(new URL(req.url || '/', 'https://creditshield.invalid').pathname); }
  catch { return send(res, 400, 'Bad Request'); }

  // Keep authoring material and standalone preview/demo pages out of the
  // runnable website. They remain in the repository for maintenance only.
  const segments = pathname.split('/').filter(Boolean);
  if (segments.some((segment) => segment.startsWith('.') || PRIVATE_STATIC_SEGMENTS.has(segment)) ||
      PRIVATE_STATIC_FILES.has(segments.at(-1)) ||
      (segments.at(-1) === 'page.html' && !ROUTABLE_STATIC_HTML.has(pathname)) ||
      pathname.endsWith('.map')) {
    return send(res, 404, 'Not Found');
  }

  const candidate = path.resolve(ROOT, `.${pathname}`);
  if (candidate !== ROOT && !candidate.startsWith(ROOT + path.sep)) return send(res, 403, 'Forbidden');

  let target = candidate;
  try {
    let info = await stat(target);
    if (info.isDirectory()) {
      target = path.join(target, 'index.html');
      info = await stat(target);
    }
    if (!info.isFile()) return send(res, 404, 'Not Found');
    res.writeHead(200, {
      'Content-Type': MIME[path.extname(target).toLowerCase()] || 'application/octet-stream',
      'Content-Length': info.size,
      'Cache-Control': path.basename(target) === 'index.html' ? 'no-store' : 'no-cache',
      'X-Content-Type-Options': 'nosniff'
    });
    if (req.method === 'HEAD') return res.end();
    createReadStream(target).pipe(res);
  } catch (error) {
    // Extensionless paths are application routes; files with extensions must exist.
    if (!path.extname(pathname) && ['GET', 'HEAD'].includes(req.method || 'GET')) {
      try {
        const entry = path.join(ROOT, 'index.html');
        const html = await readFile(entry);
        res.writeHead(200, {
          'Content-Type': 'text/html; charset=utf-8',
          'Content-Length': html.byteLength,
          'Cache-Control': 'no-store',
          'X-Content-Type-Options': 'nosniff'
        });
        return req.method === 'HEAD' ? res.end() : res.end(html);
      } catch {
        return send(res, 500, 'Application entry point is missing.');
      }
    }
    return send(res, 404, 'Not Found');
  }
});

server.listen(PORT, HOST, () => {
  console.log(`CreditShield frontend listening on http://${HOST}:${PORT}`);
});
