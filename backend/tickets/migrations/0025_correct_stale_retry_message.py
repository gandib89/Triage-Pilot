from django.db import migrations


def correct_message(apps, schema_editor):
    """Rows that already failed for good still promise an automatic retry."""
    DecisionLog = apps.get_model('tickets', 'DecisionLog')
    DecisionLog.objects.filter(
        triage_job__state='failed',
        triage_error='Triage failed. The job will retry automatically.',
    ).update(triage_error=(
        'Triage failed after the last automatic attempt. '
        'A person must handle this ticket or rerun triage.'))


class Migration(migrations.Migration):

    dependencies = [
        ('tickets', '0024_decisionlog_reply_drafted'),
    ]

    operations = [
        migrations.RunPython(correct_message, migrations.RunPython.noop),
    ]
