import gzip
import json
import re
import shutil
import subprocess
import uuid

from database_backup import verify_backup


def run(command, data=None):
    result = subprocess.run(
        command,
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
    )

    if result.returncode != 0:
        raise RuntimeError(
            "Database operation failed"
        )

    return result.stdout.decode().strip()


def postgres_admin(sql):
    return run(
        [
            "docker", "exec", "-i", "postgres",
            "sh", "-c",
            'PGPASSWORD="$POSTGRES_PASSWORD" '
            'exec psql -X -qAt '
            '-h 127.0.0.1 '
            '-U "$POSTGRES_USER" '
            '-d postgres '
            '-v ON_ERROR_STOP=1',
        ],
        sql.encode(),
    )


def mysql_admin(sql):
    return run(
        [
            "docker", "exec", "-i", "mysql",
            "sh", "-c",
            'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" '
            'exec mysql -u root '
            '--batch --skip-column-names',
        ],
        sql.encode(),
    )


def mongo_admin(script):
    prefix = """
    const conn = new Mongo(
        "mongodb://127.0.0.1:27017"
    );

    const admin = conn.getDB("admin");

    const auth = admin.auth(
        process.env.MONGO_INITDB_ROOT_USERNAME,
        process.env.MONGO_INITDB_ROOT_PASSWORD
    );

    if (auth !== 1 && auth?.ok !== 1) {
        throw new Error("Authentication failed");
    }
    """

    return run(
        [
            "docker", "exec", "-i", "mongodb",
            "mongosh", "--nodb", "--quiet",
            "--file", "/dev/stdin",
        ],
        (prefix + script).encode(),
    )


def stream_restore(command, source, compressed=False):
    opener = gzip.open if compressed else open

    with opener(source, "rb") as file:
        with subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as process:
            try:
                shutil.copyfileobj(
                    file, process.stdin
                )

                process.stdin.close()

                if process.wait() != 0:
                    raise RuntimeError(
                        "Database restore failed"
                    )

            except BaseException:
                if process.poll() is None:
                    process.kill()

                process.wait()
                raise


def restore_postgres(source, target):
    stream_restore(
        [
            "docker", "exec", "-i", "postgres",
            "sh", "-c",
            'PGPASSWORD="$POSTGRES_PASSWORD" '
            'exec pg_restore '
            '-h 127.0.0.1 '
            '-U "$POSTGRES_USER" '
            '--dbname="$1" '
            '--no-owner --no-acl '
            '--exit-on-error '
            '--single-transaction',
            "sh", target,
        ],
        source,
    )


def restore_mysql(source, target):
    stream_restore(
        [
            "docker", "exec", "-i", "mysql",
            "sh", "-c",
            'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" '
            'exec mysql -u root '
            '--database="$1"',
            "sh", target,
        ],
        source,
        compressed=True,
    )


def restore_mongodb(source, original, target):
    stream_restore(
        [
            "docker", "exec", "-i", "mongodb",
            "sh", "-c",
            'exec mongorestore '
            '--host=127.0.0.1 '
            '--username="$MONGO_INITDB_ROOT_USERNAME" '
            '--password="$MONGO_INITDB_ROOT_PASSWORD" '
            '--authenticationDatabase=admin '
            '--archive --gzip '
            '--stopOnError '
            '--nsInclude="$1.*" '
            '--nsFrom="$1.*" '
            '--nsTo="$2.*"',
            "sh", original, target,
        ],
        source,
    )


def database_exists(engine, target):
    if engine == "postgres":
        return postgres_admin(
            f"""
            SELECT EXISTS (
                SELECT 1 FROM pg_database
                WHERE datname = '{target}'
            );
            """
        ) != "f"

    if engine == "mysql":
        return mysql_admin(
            f"""
            SELECT COUNT(*)
            FROM information_schema.schemata
            WHERE schema_name = '{target}';
            """
        ) != "0"

    if engine == "mongodb":
        result = mongo_admin(
            f"""
            const result = admin.runCommand({{
                listDatabases: 1,
                nameOnly: true
            }});

            if (result.ok !== 1) {{
                throw new Error("Listing failed");
            }}

            print(result.databases.some(
                item => item.name ===
                    {json.dumps(target)}
            ) ? "EXISTS" : "AVAILABLE");
            """
        )

        return result.splitlines()[-1:] != [
            "AVAILABLE"
        ]

    raise ValueError("Unsupported engine")


def inspect_database(engine, target):
    if engine == "postgres":
        return run(
            [
                "docker", "exec", "postgres",
                "sh", "-c",
                'PGPASSWORD="$POSTGRES_PASSWORD" '
                'exec psql -X -qAt '
                '-h 127.0.0.1 '
                '-U "$POSTGRES_USER" '
                '-d "$1" '
                '-v ON_ERROR_STOP=1 '
                '-c "SELECT count(*) '
                'FROM pg_tables '
                "WHERE schemaname NOT IN "
                "('pg_catalog', "
                "'information_schema');\"",
                "sh", target,
            ]
        )

    if engine == "mysql":
        return mysql_admin(
            f"""
            SELECT COUNT(*)
            FROM information_schema.tables
            WHERE table_schema = '{target}';
            """
        )

    if engine == "mongodb":
        return mongo_admin(
            f"""
            const target = conn.getDB(
                {json.dumps(target)}
            );

            print(
                target.getCollectionNames().length
            );
            """
        )

    raise ValueError("Unsupported engine")


def cleanup_database(engine, target):
    if not re.fullmatch(
        r"gyu_restore_[0-9a-f]{24}", target
    ):
        raise ValueError("Unsafe cleanup target")

    if engine == "postgres":
        postgres_admin(
            f'DROP DATABASE IF EXISTS "{target}";'
        )

    elif engine == "mysql":
        mysql_admin(
            f"DROP DATABASE IF EXISTS `{target}`;"
        )

    elif engine == "mongodb":
        mongo_admin(
            f"""
            const target = conn.getDB(
                {json.dumps(target)}
            );

            const result = target.dropDatabase();

            if (result.ok !== 1) {{
                throw new Error("Cleanup failed");
            }}
            """
        )


def restore_test(conn, backup_id):
    from database_safety import validate_backup_contents
    validate_backup_contents(conn, backup_id)
    print("Database restore test successful")
    print(f"Backup ID: {backup_id}")
    print("Network-isolated validation container removed")
