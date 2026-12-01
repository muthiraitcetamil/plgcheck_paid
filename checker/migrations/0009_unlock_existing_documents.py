from django.db import migrations


def unlock_existing(apps, schema_editor):
    """Documents created before paid mode existed were all free: let them be re-run."""
    Submission = apps.get_model("checker", "Submission")
    Submission.objects.filter(scan_unlocked=False).update(scan_unlocked=True, unlock_reason="before_paid_mode", is_free=True)


class Migration(migrations.Migration):
    dependencies = [("checker", "0008_submission_fee_breakdown_submission_fee_inr_and_more")]
    operations = [migrations.RunPython(unlock_existing, migrations.RunPython.noop)]
