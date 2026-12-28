"""Extensible Hosting Environment Template Registry for GyuLab's Common Deployment Engine.

All templates share the single GyuLab Core provisioning, networking, TLS, Git deployment,
backup, rollback, and security pipeline: container port 8000 + GET /health.
Adding a new language/framework (Django, Flask, Spring Boot, Go, etc.) only requires
adding a new TemplateSpec entry to REGISTRY.
"""
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import core

# Files managed exclusively by GyuLab Core — never overwritten or deleted by templates.
PLATFORM_FILES = {"compose.yaml", "compose.yml", ".env"}

REGISTRY = {
    "FastAPI": {
        "id": "fastapi",
        "label": "FastAPI",
        "runtime": "Python",
        "description": "Python Backend & AI API",
        "internalPort": 8000,
        "useCoreDefault": True,
    },
    "Static Site": {
        "id": "static",
        "label": "Static Site",
        "runtime": "Nginx",
        "description": "HTML / CSS / JavaScript",
        "internalPort": 8000,
        "useCoreDefault": False,
    },
    "Static + API": {
        "id": "static-api",
        "label": "Static + API",
        "runtime": "Python + Static",
        "description": "React / Vite + FastAPI",
        "internalPort": 8000,
        "useCoreDefault": False,
    },
    "Node.js": {
        "id": "nodejs",
        "label": "Node.js",
        "runtime": "Node.js",
        "description": "Express / JavaScript",
        "internalPort": 8000,
        "useCoreDefault": False,
    },
    "Next.js": {
        "id": "nextjs",
        "label": "Next.js",
        "runtime": "Node.js / Next.js",
        "description": "React Full-stack / SSR",
        "internalPort": 8000,
        "useCoreDefault": False,
    },
    "Worker": {
        "id": "worker",
        "label": "Worker",
        "runtime": "Python Worker",
        "description": "Bots / Agents / Automation",
        "internalPort": 8000,
        "useCoreDefault": False,
    },
    "PHP": {
        "id": "php",
        "label": "PHP",
        "runtime": "PHP",
        "description": "PHP Web Application",
        "internalPort": 8000,
        "useCoreDefault": False,
    },
    "Custom Docker": {
        "id": "custom",
        "label": "Custom Docker",
        "runtime": "Docker",
        "description": "Any Language / Framework",
        "internalPort": 8000,
        "useCoreDefault": False,
    },
}


def supported_frameworks():
    return tuple(REGISTRY.keys())


def get_spec(framework):
    spec = REGISTRY.get(framework)
    if not spec:
        raise core.CoreError(f"Unsupported hosting environment: {framework}", 422)
    return spec


def _files_for(framework, project_name):
    """Return a dict of {relative_path: content} for the selected template.

    Every Dockerfile is self-contained (compatible with both legacy Docker builder
    and BuildKit) so Git repositories without a custom Dockerfile build cleanly.
    """
    if framework == "Static Site":
        dockerfile = (
            "FROM nginx:1.27-alpine\n"
            "RUN printf 'server {\\n"
            "    listen 8000;\\n"
            "    server_name _;\\n"
            "    root /usr/share/nginx/html;\\n"
            "    index index.html;\\n"
            "    location = /health {\\n"
            "        default_type application/json;\\n"
            "        return 200 \"{\\\\\"status\\\\\":\\\\\"ok\\\\\",\\\\\"template\\\\\":\\\\\"static\\\\\"}\";\\n"
            "    }\\n"
            "    location / {\\n"
            "        try_files $uri $uri/ /index.html;\\n"
            "    }\\n"
            "}\\n' > /etc/nginx/conf.d/default.conf\n"
            "COPY . /usr/share/nginx/html\n"
            "RUN rm -f /usr/share/nginx/html/Dockerfile /usr/share/nginx/html/compose.yaml /usr/share/nginx/html/.env\n"
            "EXPOSE 8000\n"
            'CMD ["nginx", "-g", "daemon off;"]\n'
        )
        index_html = (
            "<!doctype html>\n"
            '<html lang="en">\n'
            "<head>\n"
            '  <meta charset="utf-8" />\n'
            '  <meta name="viewport" content="width=device-width, initial-scale=1" />\n'
            f"  <title>{project_name} — GyuLab Static Site</title>\n"
            "  <style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#09090b;color:#f4f4f5;font-family:system-ui,sans-serif}.card{padding:2rem 2.5rem;border:1px solid #27272a;border-radius:14px;background:#111115;max-width:480px}code{background:#18181b;padding:2px 6px;border-radius:6px}</style>\n"
            "</head>\n"
            "<body>\n"
            '  <main class="card">\n'
            f"    <h1>{project_name}</h1>\n"
            "    <p>Running on <strong>GyuLab Static Site</strong> (Nginx).</p>\n"
            "    <p>Push your <code>index.html</code>, CSS, and JS files to deploy.</p>\n"
            "  </main>\n"
            "</body>\n"
            "</html>\n"
        )
        return {"Dockerfile": dockerfile, "index.html": index_html}

    if framework == "Static + API":
        dockerfile = (
            "FROM python:3.12-slim\n"
            "WORKDIR /app\n"
            "COPY requirements.txt .\n"
            "RUN pip install --no-cache-dir -r requirements.txt\n"
            "COPY . .\n"
            "EXPOSE 8000\n"
            'CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]\n'
        )
        requirements = "fastapi\nuvicorn[standard]\n"
        main_py = (
            "from pathlib import Path\n"
            "from fastapi import FastAPI\n"
            "from fastapi.responses import FileResponse\n"
            "from fastapi.staticfiles import StaticFiles\n\n"
            f'app = FastAPI(title="{project_name}")\n'
            "BASE = Path(__file__).resolve().parent\n"
            "STATIC_DIR = BASE / 'dist' if (BASE / 'dist').is_dir() else BASE / 'static'\n\n\n"
            '@app.get("/health")\n'
            "def health():\n"
            f'    return {{"status": "ok", "project": "{project_name}", "template": "static-api"}}\n\n\n'
            '@app.get("/api/hello")\n'
            "def api_hello():\n"
            f'    return {{"message": "Hello from {project_name} API", "endpoint": "/api/hello"}}\n\n\n'
            "if STATIC_DIR.is_dir():\n"
            '    app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")\n\n'
            '    @app.get("/{full_path:path}")\n'
            "    def serve_spa(full_path: str):\n"
            "        candidate = (STATIC_DIR / full_path).resolve()\n"
            "        if full_path and candidate.is_file() and STATIC_DIR.resolve() in candidate.parents:\n"
            "            return FileResponse(candidate)\n"
            '        return FileResponse(STATIC_DIR / "index.html")\n'
        )
        static_html = (
            "<!doctype html>\n"
            '<html lang="en">\n'
            "<head>\n"
            '  <meta charset="utf-8" />\n'
            '  <meta name="viewport" content="width=device-width, initial-scale=1" />\n'
            f"  <title>{project_name} — Static + API</title>\n"
            "  <style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#09090b;color:#f4f4f5;font-family:system-ui,sans-serif}.card{padding:2rem 2.5rem;border:1px solid #27272a;border-radius:14px;background:#111115;max-width:500px}pre{background:#18181b;padding:12px;border-radius:8px;overflow:auto}</style>\n"
            "</head>\n"
            "<body>\n"
            '  <main class="card">\n'
            f"    <h1>{project_name}</h1>\n"
            "    <p>Running on <strong>GyuLab Static + API</strong> (Frontend + FastAPI <code>/api</code>).</p>\n"
            '    <pre id="out">Loading /api/hello...</pre>\n'
            "  </main>\n"
            "  <script>fetch('/api/hello').then(r=>r.json()).then(d=>{document.getElementById('out').textContent=JSON.stringify(d,null,2)}).catch(e=>{document.getElementById('out').textContent=String(e)})</script>\n"
            "</body>\n"
            "</html>\n"
        )
        return {
            "Dockerfile": dockerfile,
            "requirements.txt": requirements,
            "main.py": main_py,
            "static/index.html": static_html,
        }

    if framework == "Node.js":
        dockerfile = (
            "FROM node:22-alpine\n"
            "WORKDIR /app\n"
            "COPY package*.json ./\n"
            "RUN if [ -f package.json ]; then npm install --omit=dev; fi\n"
            "COPY . .\n"
            "ENV PORT=8000\n"
            "EXPOSE 8000\n"
            'CMD ["npm", "start"]\n'
        )
        package_json = (
            "{\n"
            f'  "name": "{project_name}",\n'
            '  "version": "1.0.0",\n'
            '  "private": true,\n'
            '  "scripts": {\n'
            '    "start": "node server.js"\n'
            "  }\n"
            "}\n"
        )
        server_js = (
            'const http = require("http");\n'
            "const port = Number(process.env.PORT || 8000);\n\n"
            "const server = http.createServer((req, res) => {\n"
            '  if (req.url === "/health") {\n'
            '    res.writeHead(200, { "Content-Type": "application/json" });\n'
            f'    res.end(JSON.stringify({{ status: "ok", project: "{project_name}", runtime: "nodejs" }}));\n'
            "    return;\n"
            "  }\n"
            '  res.writeHead(200, { "Content-Type": "application/json" });\n'
            f'  res.end(JSON.stringify({{ project: "{project_name}", platform: "GyuLab", framework: "Node.js", status: "running" }}));\n'
            "});\n\n"
            'server.listen(port, "0.0.0.0", () => {\n'
            '  console.log(`Node.js server listening on :${port}`);\n'
            "});\n"
        )
        return {"Dockerfile": dockerfile, "package.json": package_json, "server.js": server_js}

    if framework == "Next.js":
        # Lightweight starter ready to accept any Next.js repo on Git deploy.
        dockerfile = (
            "FROM node:22-alpine\n"
            "WORKDIR /app\n"
            "COPY package*.json ./\n"
            "RUN if [ -f package.json ]; then npm install; fi\n"
            "COPY . .\n"
            "RUN if [ -f next.config.js ] || [ -f next.config.mjs ] || [ -f next.config.ts ]; then npm run build; fi\n"
            "ENV PORT=8000\n"
            "ENV HOSTNAME=0.0.0.0\n"
            "EXPOSE 8000\n"
            'CMD ["npm", "start"]\n'
        )
        package_json = (
            "{\n"
            f'  "name": "{project_name}",\n'
            '  "version": "1.0.0",\n'
            '  "private": true,\n'
            '  "scripts": {\n'
            '    "dev": "node server.js",\n'
            '    "build": "echo Starter ready for Next.js Git deploy",\n'
            '    "start": "node server.js"\n'
            "  }\n"
            "}\n"
        )
        server_js = (
            'const http = require("http");\n'
            "const port = Number(process.env.PORT || 8000);\n\n"
            "const html = `<!doctype html><html><head><meta charset='utf-8'><title>"
            + project_name
            + " — Next.js</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#09090b;color:#f4f4f5;font-family:system-ui,sans-serif}.card{padding:2rem 2.5rem;border:1px solid #27272a;border-radius:14px;background:#111115;max-width:500px}code{background:#18181b;padding:2px 6px;border-radius:6px}</style></head><body><main class='card'><h1>"
            + project_name
            + "</h1><p>Running on <strong>GyuLab Next.js</strong> runtime (Node 22).</p><p>Connect your Next.js repository in <code>Git &amp; Deployment</code> (ensure <code>start</code> binds <code>PORT=8000</code> and exposes <code>/health</code>).</p></main></body></html>`;\n\n"
            "http.createServer((req, res) => {\n"
            '  if (req.url === "/health") {\n'
            '    res.writeHead(200, { "Content-Type": "application/json" });\n'
            f'    res.end(JSON.stringify({{ status: "ok", project: "{project_name}", framework: "Next.js" }}));\n'
            "    return;\n"
            "  }\n"
            '  res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });\n'
            "  res.end(html);\n"
            '}).listen(port, "0.0.0.0");\n'
        )
        return {"Dockerfile": dockerfile, "package.json": package_json, "server.js": server_js}

    if framework == "Worker":
        dockerfile = (
            "FROM python:3.12-slim\n"
            "WORKDIR /app\n"
            "COPY . .\n"
            "RUN if [ -f requirements.txt ]; then pip install --no-cache-dir -r requirements.txt; fi\n"
            "EXPOSE 8000\n"
            'CMD ["python", "-u", "worker.py"]\n'
        )
        worker_py = (
            "import json\n"
            "import threading\n"
            "import time\n"
            "from http.server import BaseHTTPRequestHandler, HTTPServer\n\n"
            'STATE = {"status": "ok", "project": "' + project_name + '", "framework": "Worker", "ticks": 0}\n\n\n'
            "def background_loop():\n"
            "    while True:\n"
            '        STATE["ticks"] += 1\n'
            '        print(f"[worker] {STATE[\'project\']} heartbeat tick={STATE[\'ticks\']}", flush=True)\n'
            "        time.sleep(30)\n\n\n"
            "class HealthHandler(BaseHTTPRequestHandler):\n"
            "    def do_GET(self):\n"
            "        body = json.dumps(STATE).encode()\n"
            "        self.send_response(200)\n"
            '        self.send_header("Content-Type", "application/json")\n'
            '        self.send_header("Content-Length", str(len(body)))\n'
            "        self.end_headers()\n"
            "        self.wfile.write(body)\n\n"
            "    def log_message(self, format, *args):\n"
            "        return\n\n\n"
            'if __name__ == "__main__":\n'
            "    threading.Thread(target=background_loop, daemon=True).start()\n"
            '    HTTPServer(("0.0.0.0", 8000), HealthHandler).serve_forever()\n'
        )
        return {"Dockerfile": dockerfile, "worker.py": worker_py}

    if framework == "PHP":
        dockerfile = (
            "FROM php:8.3-apache\n"
            "RUN sed -ri 's/Listen 80/Listen 8000/g' /etc/apache2/ports.conf \\\n"
            " && sed -ri 's/:80>/:8000>/g' /etc/apache2/sites-available/000-default.conf \\\n"
            " && a2enmod rewrite \\\n"
            " && printf 'Alias /health /var/www/gyulab-health.php\\n' > /etc/apache2/conf-enabled/gyulab-health.conf \\\n"
            " && printf '<?php header(\"Content-Type: application/json\"); echo json_encode([\"status\"=>\"ok\",\"template\"=>\"php\"]); ?>\\n' > /var/www/gyulab-health.php\n"
            "WORKDIR /var/www/html\n"
            "COPY . /var/www/html/\n"
            "RUN rm -f /var/www/html/Dockerfile /var/www/html/compose.yaml /var/www/html/.env\n"
            "EXPOSE 8000\n"
        )
        index_php = (
            "<?php\n"
            "header('Content-Type: text/html; charset=utf-8');\n"
            "?>\n"
            "<!doctype html>\n"
            '<html lang="en">\n'
            "<head>\n"
            '  <meta charset="utf-8" />\n'
            '  <meta name="viewport" content="width=device-width, initial-scale=1" />\n'
            f"  <title>{project_name} — GyuLab PHP</title>\n"
            "  <style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#09090b;color:#f4f4f5;font-family:system-ui,sans-serif}.card{padding:2rem 2.5rem;border:1px solid #27272a;border-radius:14px;background:#111115;max-width:480px}code{background:#18181b;padding:2px 6px;border-radius:6px}</style>\n"
            "</head>\n"
            "<body>\n"
            '  <main class="card">\n'
            f"    <h1>{project_name}</h1>\n"
            "    <p>Running on <strong>GyuLab PHP</strong> (PHP <?php echo PHP_VERSION; ?> + Apache).</p>\n"
            "    <p>Push your <code>index.php</code> application to deploy.</p>\n"
            "  </main>\n"
            "</body>\n"
            "</html>\n"
        )
        return {"Dockerfile": dockerfile, "index.php": index_php}

    if framework == "Custom Docker":
        dockerfile = (
            "FROM python:3.12-slim\n"
            "WORKDIR /app\n"
            "COPY server.py .\n"
            "EXPOSE 8000\n"
            'CMD ["python", "-u", "server.py"]\n'
        )
        server_py = (
            "import json\n"
            "from http.server import BaseHTTPRequestHandler, HTTPServer\n\n"
            "class Handler(BaseHTTPRequestHandler):\n"
            "    def do_GET(self):\n"
            "        payload = {\n"
            f'            "project": "{project_name}",\n'
            '            "framework": "Custom Docker",\n'
            '            "status": "ok",\n'
            '            "hint": "Replace Dockerfile in your Git repo with any language (Go, Rust, Java, .NET, etc.) listening on port 8000 with GET /health",\n'
            "        }\n"
            "        body = json.dumps(payload).encode()\n"
            "        self.send_response(200)\n"
            '        self.send_header("Content-Type", "application/json")\n'
            '        self.send_header("Content-Length", str(len(body)))\n'
            "        self.end_headers()\n"
            "        self.wfile.write(body)\n\n"
            "    def log_message(self, format, *args):\n"
            "        return\n\n"
            'if __name__ == "__main__":\n'
            '    HTTPServer(("0.0.0.0", 8000), Handler).serve_forever()\n'
        )
        return {"Dockerfile": dockerfile, "server.py": server_py}

    raise core.CoreError(f"Template files not defined for {framework}", 500)


def _wait_health(host_port, timeout_seconds=45):
    url = f"http://127.0.0.1:{int(host_port)}/health"
    deadline = time.monotonic() + timeout_seconds
    last_err = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if 200 <= resp.status < 400:
                    return
        except (urllib.error.URLError, OSError) as exc:
            last_err = str(exc)
        time.sleep(1.0)
    raise core.CoreError(f"Template container failed health check on /health ({last_err or 'timeout'})", 503)


def apply_template(project_row, framework):
    """Overlay the selected template onto a freshly provisioned project and rebuild its container."""
    spec = get_spec(framework)
    if spec["useCoreDefault"]:
        return spec

    name = core.valid_project(project_row["name"])
    project_dir = Path(project_row["path"])
    if project_dir != Path("/srv/projects") / name or project_dir.is_symlink() or not project_dir.is_dir():
        raise core.CoreError("Unsafe project directory for template provisioning", 409)

    files = _files_for(framework, name)

    # Remove initial FastAPI app files while strictly preserving GyuLab platform files.
    for entry in list(project_dir.iterdir()):
        if entry.name in PLATFORM_FILES:
            continue
        if entry.is_symlink() or entry.is_file():
            entry.unlink()
        elif entry.is_dir():
            shutil.rmtree(entry)

    for rel, content in files.items():
        target = (project_dir / rel).resolve()
        if project_dir.resolve() not in target.parents:
            raise core.CoreError("Unsafe template target path", 500)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        os.chmod(target, 0o644)

    # Rebuild and recreate the container using the existing Core compose.yaml
    res = subprocess.run(
        ["docker", "compose", "-p", f"gyulab-{name}", "up", "-d", "--build", "--force-recreate"],
        cwd=str(project_dir),
        capture_output=True,
        text=True,
        timeout=300,
    )
    if res.returncode != 0:
        tail = (res.stderr or res.stdout or "").strip().splitlines()[-3:]
        raise core.CoreError(f"Failed to build {framework} template: {' | '.join(tail)[:220]}", 503)

    _wait_health(project_row["port"], timeout_seconds=45)
    return spec
