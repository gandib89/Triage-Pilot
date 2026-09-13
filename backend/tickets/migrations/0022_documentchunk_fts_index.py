from django.db import migrations


def create_fts_index(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute(
            "CREATE INDEX documentchunk_fts_idx ON tickets_documentchunk "
            "USING GIN (to_tsvector('english', coalesce(section, '') || ' ' || coalesce(content, '')))"
        )


def drop_fts_index(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute('DROP INDEX IF EXISTS documentchunk_fts_idx')


class Migration(migrations.Migration):
    dependencies = [('tickets', '0021_unique_source_identifier')]
    operations = [migrations.RunPython(create_fts_index, drop_fts_index)]
