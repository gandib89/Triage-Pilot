from django.db import migrations, models


def mark_drafted_replies(apps, schema_editor):
    """Old rows mixed drafted replies and escalation reasons in proposed_action.

    Only an already-approved text that cites one of its own sources, as the
    draft prompt asks, is kept visible. Everything else is treated as internal:
    undecided rows need a staff-written reply or a rerun. A hidden reply that
    was genuine can be restored by ticking reply_drafted in the admin.
    """
    DecisionLog = apps.get_model('tickets', 'DecisionLog')
    for row in DecisionLog.objects.filter(human_decision='approved').iterator():
        if row.proposed_action.startswith('Could not parse agent response'):
            continue
        if any(f'[{source}]' in row.proposed_action for source in row.sources_used or []):
            row.reply_drafted = True
            row.save(update_fields=['reply_drafted'])


class Migration(migrations.Migration):

    dependencies = [
        ('tickets', '0023_policy_applicability'),
    ]

    operations = [
        migrations.AddField(
            model_name='decisionlog',
            name='reply_drafted',
            field=models.BooleanField(default=False, help_text='proposed_action is a reply drafted for the customer. When off it is an internal note (an escalation reason) and is never sent.'),
        ),
        migrations.RunPython(mark_drafted_replies, migrations.RunPython.noop),
    ]
