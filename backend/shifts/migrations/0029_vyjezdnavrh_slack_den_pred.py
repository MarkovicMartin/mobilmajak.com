from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('shifts', '0028_servis_zauceni_zaucovatel'),
    ]

    operations = [
        migrations.AddField(
            model_name='vyjezdnavrh',
            name='slack_den_pred_at',
            field=models.DateTimeField(
                blank=True,
                null=True,
                verbose_name='Slack připomínka den před směnou',
            ),
        ),
    ]
