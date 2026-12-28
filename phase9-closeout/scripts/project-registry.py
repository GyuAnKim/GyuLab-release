#!/usr/bin/python3

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import os

from pathlib import Path
from contextlib import closing
from gyulab_settings import internal_domain

DB_PATH = Path("/var/lib/gyulab/registry.db")
PROJECT_ROOT = Path("/srv/projects")

MIN_PORT = 8100
MAX_PORT = 8999

RESERVED_NAMES = {
    "admin", "api", "main", "portfolio",
    "postgres", "mysql", "mongodb",
    "ns", "server", "db", "monitor",
    "storage", "staging", "test", "ai", "default"
}


def connect():
    if not DB_PATH.is_file():
        raise RuntimeError("Registry database not found")

    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def validate_name(name):
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,39}", name):
        raise ValueError("Invalid project name")

    if name in RESERVED_NAMES:
        raise ValueError("Reserved project name")


def validate_port(port):
    if not MIN_PORT <= port <= MAX_PORT:
        raise ValueError("Invalid port")


def get_reserved_ports(conn):
    rows = conn.execute("SELECT port FROM projects")
    return {row["port"] for row in rows}


def get_project_ports():
    ports = set()

    for directory in PROJECT_ROOT.iterdir():
        if directory.is_symlink() or not directory.is_dir():
            continue

        env_file = directory / ".env"

        if env_file.is_symlink() or not env_file.is_file():
            continue

        for line in env_file.read_text().splitlines():
            if line.startswith("APP_PORT="):
                value = line.split("=", 1)[1].strip()

                if value.isdigit():
                    ports.add(int(value))

    return ports


def get_listening_ports():
    result = subprocess.run(
        ["ss", "-H", "-ltn"],
        capture_output=True,
        text=True,
        check=True
    )

    ports = set()

    for line in result.stdout.splitlines():
        fields = line.split()

        if len(fields) >= 4:
            value = fields[3].rsplit(":", 1)[-1]

            if value.isdigit():
                ports.add(int(value))

    return ports


def get_unavailable_ports(conn):
    return (
        get_reserved_ports(conn)
        | get_project_ports()
        | get_listening_ports()
    )


def next_port(conn):
    unavailable = get_unavailable_ports(conn)

    for port in range(MIN_PORT, MAX_PORT + 1):
        if port not in unavailable:
            return port

    raise RuntimeError("No available ports")


def list_projects(conn):
    rows = conn.execute("""
        SELECT *
        FROM projects
        ORDER BY port
    """)

    return [dict(row) for row in rows]


def get_project(conn, name):
    validate_name(name)

    row = conn.execute(
        "SELECT * FROM projects WHERE name = ?",
        (name,)
    ).fetchone()

    if row is None:
        raise ValueError("Project not found")

    return dict(row)


def reserve_project(conn, name, port=None):
    validate_name(name)

    try:
        conn.execute("BEGIN IMMEDIATE")

        path = PROJECT_ROOT / name

        if path.exists() or path.is_symlink():
            raise ValueError("Project directory already exists")

        if port is None:
            port = next_port(conn)
        else:
            validate_port(port)

            if port in get_unavailable_ports(conn):
                raise ValueError("Port already reserved or in use")

        conn.execute("""
            INSERT INTO projects (
                name,
                stack,
                port,
                domain,
                path,
                visibility,
                deployment_status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            name,
            "fastapi",
            port,
            f"{name}.{internal_domain()}",
            str(path),
            "private",
            "provisioning"
        ))

        conn.commit()
        return port

    except Exception:
        conn.rollback()
        raise


def update_status(conn, name, status):
    validate_name(name)

    allowed = {"provisioning", "deployed", "failed"}

    if status not in allowed:
        raise ValueError("Invalid deployment status")

    with conn:
        cursor = conn.execute("""
            UPDATE projects
            SET deployment_status = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE name = ?
        """, (status, name))

        if cursor.rowcount == 0:
            raise ValueError("Project not found")


def main():
    if os.geteuid() != 0:
        raise PermissionError("Run this command with sudo")

    parser = argparse.ArgumentParser(
        description="GyuLab Project Registry"
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True
    )

    commands.add_parser("list")
    commands.add_parser("next-port")

    info = commands.add_parser("info")
    info.add_argument("name")

    reserve = commands.add_parser("reserve")
    reserve.add_argument("name")
    reserve.add_argument("port", type=int, nargs="?")

    status = commands.add_parser("set-status")
    status.add_argument("name")
    status.add_argument(
        "status",
        choices=["provisioning", "deployed", "failed"]
    )

    args = parser.parse_args()

    with closing(connect()) as conn:

        match args.command:

            case "list":
                print(json.dumps(
                    list_projects(conn),
                    indent=2
                ))

            case "info":
                print(json.dumps(
                    get_project(conn, args.name),
                    indent=2
                ))

            case "next-port":
                print(next_port(conn))

            case "reserve":
                print(reserve_project(
                    conn,
                    args.name,
                    args.port
                ))

            case "set-status":
                update_status(
                    conn,
                    args.name,
                    args.status
                )
                print("Status updated")


if __name__ == "__main__":
    try:
        main()

    except (
        ValueError,
        RuntimeError,
        OSError,
        sqlite3.Error,
        subprocess.SubprocessError
    ) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
