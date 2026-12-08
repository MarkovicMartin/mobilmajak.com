from django.db import migrations, models
import django.db.models.deletion
import users.fields


class Migration(migrations.Migration):

    dependencies = [
        ('finance', '0018_energie_zbozi_sklad_slouceni'),
    ]

    operations = [
        migrations.CreateModel(
            name='FinanceExtractSablona',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('dodavatel_ico', models.CharField(blank=True, db_index=True, default='', max_length=20)),
                ('dodavatel_nazev', models.CharField(blank=True, default='', max_length=200)),
                ('pole', models.CharField(choices=[
                    ('castka_bez_dph', 'Základ bez DPH'),
                    ('dph_castka', 'DPH'),
                    ('castka_celkem', 'Celkem'),
                    ('cislo_faktury', 'Číslo faktury'),
                    ('vs', 'VS'),
                    ('datum_vystaveni', 'Datum vystavení'),
                ], db_index=True, max_length=32)),
                ('strana', models.PositiveSmallIntegerField(default=1)),
                ('x', models.DecimalField(decimal_places=5, max_digits=8)),
                ('y', models.DecimalField(decimal_places=5, max_digits=8)),
                ('w', models.DecimalField(decimal_places=5, max_digits=8)),
                ('h', models.DecimalField(decimal_places=5, max_digits=8)),
                ('hodnota_priklad', models.CharField(blank=True, default='', max_length=64)),
                ('aktivni', models.BooleanField(default=True)),
                ('vytvoril_user_id', models.IntegerField(blank=True, null=True)),
                ('vytvoreno', users.fields.SafeDateTimeField(auto_now_add=True)),
                ('upraveno', users.fields.SafeDateTimeField(blank=True, null=True)),
                ('zdroj_doklad', models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name='extract_sablony', to='finance.financedoklad',
                )),
            ],
            options={
                'verbose_name': 'Šablona vyčítání FA',
                'verbose_name_plural': 'Šablony vyčítání FA',
                'db_table': 'finance_extract_sablona',
                'ordering': ['-id'],
            },
        ),
        migrations.AddIndex(
            model_name='financeextractsablona',
            index=models.Index(fields=['dodavatel_ico', 'pole', 'aktivni'], name='finance_ext_dodavat_42f156_idx'),
        ),
    ]
