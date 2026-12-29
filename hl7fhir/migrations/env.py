"""Runs the database migrations.

Created On 29 December 2026
"""

from alembic import context

from hl7fhir.inbox import metadata

context.configure(connection=context.config.attributes["connection"], target_metadata=metadata)
with context.begin_transaction():
    # several copies of the service may start at once; only one may change the tables.
    if context.get_bind().dialect.name == "postgresql":
        context.execute("SELECT pg_advisory_xact_lock(70200301)")
    context.run_migrations()
