import { createServer, type IncomingMessage, type ServerResponse } from 'node:http';

interface DemoUser {
  id: string;
  name: string;
  email: string;
  [key: string]: unknown;
}

const port = Number.parseInt(process.env.DEMO_PORT ?? '4173', 10);
const host = process.env.DEMO_HOST ?? '127.0.0.1';
const users = new Map<string, DemoUser>();

const html = `<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Playwright Demo</title>
    <style>
      body { font-family: system-ui, sans-serif; margin: 3rem auto; max-width: 42rem; padding: 0 1rem; }
      form { display: flex; gap: .5rem; margin-top: 1.5rem; }
      input, button { font: inherit; padding: .55rem .7rem; }
      #greeting { margin-top: 1.5rem; min-height: 1.5rem; }
      [data-testid="api-status"] { color: #176b39; }
    </style>
  </head>
  <body>
    <main>
      <h1>Playwright Demo</h1>
      <p data-testid="api-status">checking</p>
      <form id="greeting-form">
        <label for="name">Name</label>
        <input id="name" name="name" type="text" required autocomplete="off">
        <button type="submit">Greet</button>
      </form>
      <p id="greeting" data-testid="greeting" aria-live="polite"></p>
    </main>
    <script>
      const status = document.querySelector('[data-testid="api-status"]');
      const greeting = document.querySelector('[data-testid="greeting"]');
      const form = document.querySelector('#greeting-form');
      fetch('/api/status')
        .then((response) => response.json())
        .then((data) => { status.textContent = data.status; })
        .catch(() => { status.textContent = 'offline'; });

      form.addEventListener('submit', (event) => {
        event.preventDefault();
        const name = new FormData(form).get('name');
        greeting.textContent = 'Hello, ' + name + '!';
      });
    </script>
  </body>
</html>`;

const server = createServer(async (request, response) => {
  try {
    await routeRequest(request, response);
  } catch (error) {
    console.error(error);
    sendJson(response, 500, { error: 'Internal server error' });
  }
});

async function routeRequest(
  request: IncomingMessage,
  response: ServerResponse,
): Promise<void> {
  const method = request.method ?? 'GET';
  const requestUrl = new URL(request.url ?? '/', `http://${host}:${port}`);

  if (method === 'GET' && requestUrl.pathname === '/') {
    response.writeHead(200, {
      'content-type': 'text/html; charset=utf-8',
      'cache-control': 'no-store',
    });
    response.end(html);
    return;
  }

  if (method === 'GET' && requestUrl.pathname === '/api/status') {
    sendJson(response, 200, { status: 'online', service: 'playwright-demo' });
    return;
  }

  if (method === 'GET' && requestUrl.pathname === '/api/users') {
    sendJson(response, 200, { users: [...users.values()] });
    return;
  }

  if (method === 'POST' && requestUrl.pathname === '/api/users') {
    const payload = await readJson(request);
    const user = validateUser(payload);
    users.set(user.id, user);
    sendJson(response, 201, { user });
    return;
  }

  const userMatch = requestUrl.pathname.match(/^\/api\/users\/([^/]+)$/);
  if (method === 'GET' && userMatch) {
    const user = users.get(decodeURIComponent(userMatch[1]!));
    if (!user) {
      sendJson(response, 404, { error: 'User not found' });
      return;
    }

    sendJson(response, 200, user);
    return;
  }

  sendJson(response, 404, { error: 'Not found' });
}

function validateUser(value: unknown): DemoUser {
  if (!value || typeof value !== 'object') {
    throw new Error('User payload must be an object');
  }

  const candidate = value as Record<string, unknown>;
  if (
    typeof candidate.id !== 'string' ||
    typeof candidate.name !== 'string' ||
    typeof candidate.email !== 'string'
  ) {
    throw new Error('User must include string id, name, and email properties');
  }

  return { ...candidate, id: candidate.id, name: candidate.name, email: candidate.email };
}

async function readJson(request: IncomingMessage): Promise<unknown> {
  const chunks: Buffer[] = [];

  for await (const chunk of request) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
    if (Buffer.concat(chunks).length > 1_048_576) {
      throw new Error('Request body is too large');
    }
  }

  const body = Buffer.concat(chunks).toString('utf8');
  return body.length === 0 ? {} : JSON.parse(body);
}

function sendJson(
  response: ServerResponse,
  statusCode: number,
  body: unknown,
): void {
  response.writeHead(statusCode, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
  });
  response.end(JSON.stringify(body));
}

server.listen(port, host, () => {
  console.log(`Playwright demo server listening on http://${host}:${port}`);
});

function shutdown(signal: NodeJS.Signals): void {
  console.log(`Received ${signal}; stopping demo server`);
  server.close((error) => {
    if (error) {
      console.error(error);
      process.exitCode = 1;
    }
  });
}

process.once('SIGINT', () => shutdown('SIGINT'));
process.once('SIGTERM', () => shutdown('SIGTERM'));