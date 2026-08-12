"""contacts become reusable people (many-to-many with opportunities)

Revision ID: 0002
Revises: 0001
Create Date: 2026-08-09

Before: a contact was a child of ONE opportunity (`contacts.opportunity_id`
NOT NULL, ON DELETE CASCADE). A recruiter fronting three opportunities meant
three duplicate rows, and there was no way to "reuse an existing POC".

After: `contacts` is a table of PEOPLE (no opportunity_id). A new join table
`opportunity_contacts` links opportunities to contacts many-to-many. The primary
POC is still recorded on `opportunities.primary_contact_id`.

Backfill is 1:1 (each existing contact -> one join row); it does NOT merge
same-named duplicates, so existing data is preserved exactly. De-duplication of
people happens going forward, in the service's find_or_create_contact.

Downgrade is lossy by nature: a contact shared by several opportunities collapses
back to a single owner (the lowest opportunity_id); contacts linked to no
opportunity are dropped.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Join table. Both FKs cascade: deleting an opportunity removes its links
    #    but LEAVES the person; deleting a person removes their links.
    op.execute(
        """
        CREATE TABLE opportunity_contacts (
            opportunity_id  INTEGER NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
            contact_id      INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
            PRIMARY KEY (opportunity_id, contact_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX opportunity_contacts_contact_id_idx "
        "ON opportunity_contacts (contact_id)"
    )

    # 2. Backfill one link per existing contact, preserving current associations.
    op.execute(
        "INSERT INTO opportunity_contacts (opportunity_id, contact_id) "
        "SELECT opportunity_id, id FROM contacts"
    )

    # 3. Drop the now-redundant owning column (its inline FK goes with it).
    op.execute("DROP INDEX IF EXISTS contacts_opportunity_id_idx")
    op.execute("ALTER TABLE contacts DROP COLUMN opportunity_id")


def downgrade() -> None:
    # Re-add the owning column, backfill from the join (lowest opportunity wins).
    op.execute("ALTER TABLE contacts ADD COLUMN opportunity_id INTEGER")
    op.execute(
        """
        UPDATE contacts c
        SET opportunity_id = (
            SELECT MIN(oc.opportunity_id)
            FROM opportunity_contacts oc
            WHERE oc.contact_id = c.id
        )
        """
    )
    # A person linked to no opportunity can't satisfy NOT NULL — drop them.
    op.execute("DELETE FROM contacts WHERE opportunity_id IS NULL")
    op.execute("ALTER TABLE contacts ALTER COLUMN opportunity_id SET NOT NULL")
    op.execute(
        "ALTER TABLE contacts "
        "ADD CONSTRAINT contacts_opportunity_id_fkey "
        "FOREIGN KEY (opportunity_id) REFERENCES opportunities(id) ON DELETE CASCADE"
    )
    op.execute(
        "CREATE INDEX contacts_opportunity_id_idx ON contacts (opportunity_id)"
    )
    op.execute("DROP TABLE opportunity_contacts")
