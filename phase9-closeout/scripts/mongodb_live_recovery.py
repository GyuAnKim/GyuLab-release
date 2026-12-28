import json
import os
import re
import secrets

from pathlib import Path
from datetime import datetime, timezone

from database_backup import (
    create_backup,
    verify_backup,
)

from database_restore import mongo_admin

from database_recovery import (
    get_target,
    get_backup,
    validate_target_backup,
    update_status,
)

from mongodb_recovery import (
    validate_name,
    database_exists,
    restore_archive,
    inspect_documents,
)


RECOVERY_ROOT = Path(
    "/var/lib/gyulab/databases/recovery"
)


def load_credentials(target):
    path = Path(target["credential_path"])

    expected = Path(
        "/var/lib/gyulab/databases/credentials"
    ) / f"{target['project']}-mongodb.json"

    if path != expected or path.is_symlink():
        raise ValueError("Unsafe credential path")

    info = path.stat()

    if (
        not path.is_file()
        or info.st_uid != 0
        or info.st_mode & 0o077
    ):
        raise ValueError("Unsafe credential file")

    credentials = json.loads(path.read_text())

    expected_values = {
        "project": target["project"],
        "engine": "mongodb",
        "database": target["database_name"],
        "username": target["username"],
        "host": target["host"],
        "port": target["port"],
        "auth_source": target["database_name"],
    }

    for key, value in expected_values.items():
        if credentials.get(key) != value:
            raise ValueError(
                f"Credential mismatch: {key}"
            )

    if not re.fullmatch(
        r"[a-f0-9]{64}",
        credentials["password"]
    ):
        raise ValueError("Invalid password")

    return credentials


def inspect_collections(database):
    database = validate_name(database)

    result = mongo_admin(
        f"""
        const target = conn.getDB(
            {json.dumps(database)}
        );

        const collections =
            target.getCollectionInfos();

        print(JSON.stringify(
            collections.map(item => ({{
                name: item.name,
                type: item.type
            }}))
        ));
        """
    )

    return json.loads(
        result.splitlines()[-1]
    )


def validate_test_database(database):
    allowed = {
        "_gyulab_metadata",
        "gyulab_recovery_test",
    }

    collections = inspect_collections(database)

    for item in collections:
        if (
            item["name"] not in allowed
            or item["type"] != "collection"
        ):
            raise RuntimeError(
                "Unsupported collection in test database"
            )


def clear_collections(database):
    database = validate_name(database)

    validate_test_database(database)

    mongo_admin(
        f"""
        const target = conn.getDB(
            {json.dumps(database)}
        );

        for (const name of
            target.getCollectionNames()) {{

            if (![
                "_gyulab_metadata",
                "gyulab_recovery_test"
            ].includes(name)) {{
                throw new Error(
                    "Unexpected collection"
                );
            }}

            if (!target.getCollection(name).drop()) {{
                throw new Error(
                    "Collection removal failed"
                );
            }}
        }}
        """
    )


def validate_archive(source, original):
    suffix = secrets.token_hex(12)

    temporary = f"gyu_restore_{suffix}"
    username = f"{temporary}_u"
    password = secrets.token_hex(32)

    if database_exists(temporary):
        raise RuntimeError(
            "Temporary database collision"
        )

    created = False

    try:
        mongo_admin(
            f"""
            const target = conn.getDB(
                {json.dumps(temporary)}
            );

            if (target.getUser(
                {json.dumps(username)}
            ) !== null) {{
                throw new Error(
                    "Temporary user collision"
                );
            }}

            target.createUser({{
                user: {json.dumps(username)},
                pwd: {json.dumps(password)},
                roles: [{{
                    role: "readWrite",
                    db: {json.dumps(temporary)}
                }}]
            }});
            """
        )

        created = True

        restore_archive(
            source,
            original,
            temporary,
            username,
            password,
        )

        validate_test_database(temporary)

        documents = inspect_documents(
            temporary
        )

        if not documents:
            raise RuntimeError(
                "Test documents missing"
            )

        return documents

    finally:
        if created:
            mongo_admin(
                f"""
                const target = conn.getDB(
                    {json.dumps(temporary)}
                );

                target.dropUser(
                    {json.dumps(username)}
                );

                const result =
                    target.dropDatabase();

                if (result.ok !== 1) {{
                    throw new Error(
                        "Temporary cleanup failed"
                    );
                }}
                """
            )


def restore_mongodb_database(conn, project, backup_id, simulate_failure=False):
    from database_operations import restore_managed
    return restore_managed(conn, project, "mongodb", backup_id, simulate_failure)
