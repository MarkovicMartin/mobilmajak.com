from django.db import migrations


def forward(apps, schema_editor):
    from finance.kategorie_slouceni import sloucit_energie_a_zbozi_sklad

    sloucit_energie_a_zbozi_sklad(
        apps.get_model('finance', 'NakladKategorie'),
        apps.get_model('finance', 'NakladPolozka'),
        apps.get_model('finance', 'FioKategorizacniPravidlo'),
    )
    # VS/protiúčet 1999 chytily všechny kartové nákupy do IT
    Pravidlo = apps.get_model('finance', 'FioKategorizacniPravidlo')
    Pravidlo.objects.filter(vs='1999', protiucet='', aktivni=True).update(aktivni=False)
    Pravidlo.objects.filter(protiucet='1999', vs='', aktivni=True).update(aktivni=False)


class Migration(migrations.Migration):

    dependencies = [
        ('finance', '0017_doplnkova_pravidla'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
