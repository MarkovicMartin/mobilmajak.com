from django.db import migrations


def seed_forward(apps, schema_editor):
    from finance.kategorizace import seed_doplnkova_pravidla

    seed_doplnkova_pravidla(
        apps.get_model('finance', 'FioKategorizacniPravidlo'),
        apps.get_model('finance', 'NakladKategorie'),
    )


class Migration(migrations.Migration):

    dependencies = [
        ('finance', '0016_financedoklad_druh'),
    ]

    operations = [
        migrations.RunPython(seed_forward, migrations.RunPython.noop),
    ]
