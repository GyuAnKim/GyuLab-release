"""External developer-only API allowlist; no administrator or internal endpoints."""
import re
from . import platform_config

HOST=platform_config.DEVELOPER_HOST
ORIGIN="https://"+HOST if HOST else ""
GET_PATHS={
    "/api/v1/auth/me","/api/v1/overview","/api/v1/projects",
    "/api/v1/deployments","/api/v1/notifications",
}
POST_PATHS={
    "/api/v1/auth/login","/api/v1/auth/mfa/verify",
    "/api/v1/auth/logout","/api/v1/auth/change-password",
    "/api/v1/auth/mfa/setup","/api/v1/auth/mfa/enable",
}
PROJECT=r"[a-zA-Z0-9_-]{1,80}"
PROJECT_READ=re.compile(r"/api/v1/projects/"+PROJECT+r"(?:/(?:logs|git(?:/branches|/commits)?|workspace|profiles(?:/prof_[a-f0-9]{16})?))?")
JOB_READ=re.compile(r"/api/v1/jobs/[a-f0-9]{32}")
EXECUTE=re.compile(r"/api/v1/projects/"+PROJECT+r"/workspace/(?:execute|db_query|db_console_open|db_console_ticket|db_credentials)")


def is_portal(request):
    return bool(HOST and request.url.hostname==HOST)


def permits(method,path):
    if method=="GET":
        return path in GET_PATHS or bool(PROJECT_READ.fullmatch(path) or JOB_READ.fullmatch(path))
    if method=="POST":
        return path in POST_PATHS or bool(EXECUTE.fullmatch(path))
    return False
