// 연습용 화면을 띄운다: `npm start` → http://localhost:4173/ (다른 포트는 PORT=5000 npm start)
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, join, normalize, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('.', import.meta.url));
const types = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8' };
const port = Number(process.env.PORT) || 4173;

createServer(async (request, response) => {
  const path = new URL(request.url, 'http://localhost').pathname;
  const file = normalize(join(root, path === '/' ? 'public/index.html' : path));
  if (!file.startsWith(root) || !(file.startsWith(join(root, 'public') + sep) || file.startsWith(join(root, 'src') + sep))) {
    response.writeHead(404).end();
    return;
  }
  try {
    const body = await readFile(file);
    response.writeHead(200, { 'content-type': types[extname(file)] ?? 'application/octet-stream', 'cache-control': 'no-store' });
    response.end(body);
  } catch {
    response.writeHead(404).end();
  }
}).listen(port, '127.0.0.1', () => {
  console.log(`연습용 화면: http://localhost:${port}/`);
});
