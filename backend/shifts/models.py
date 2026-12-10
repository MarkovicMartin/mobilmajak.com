from django.db import models
from users.fields import SafeDateTimeField
from users.models import WebUser

class Smena(models.Model):
    """Model pro směny prodejců"""
    
    TYP_SMENY = [
        ('prace', 'Práce'),
        ('dovolena', 'Dovolená'),
        ('nemoc', 'Nemocenská'),
    ]

    BRIGADNIK_REZIM = [
        ('prodejce', 'Jako prodejce'),
        ('vypomoc', 'Výpomoc'),
    ]

    POZICE_SMENY = [
        ('prodej', 'Prodej'),
        ('servis', 'Servisní technik'),
        ('vypomoc', 'Výpomoc'),
        ('skoleni', 'Školení'),
        ('backoffice', 'Backoffice'),
        ('home_office', 'Home office'),
    ]
    
    user = models.ForeignKey(WebUser, on_delete=models.CASCADE, related_name='smeny')
    prodejna = models.ForeignKey(
        'stores.Prodejna',
        on_delete=models.CASCADE,
        verbose_name="Prodejna",
        related_name='smeny',
        null=True,
        blank=True,
    )
    datum = models.DateField()
    cas_od = models.TimeField()
    cas_do = models.TimeField()
    typ_smeny = models.CharField(max_length=20, choices=TYP_SMENY, default='prace')
    brigadnik_rezim = models.CharField(
        max_length=20,
        choices=BRIGADNIK_REZIM,
        default='prodejce',
        blank=True,
        verbose_name='Režim brigádníka',
        help_text='Výpomoc: 150 bodů/h bez provize. Jako prodejce: sazba z profilu + provize.',
    )
    pozice_smeny = models.CharField(
        max_length=20,
        choices=POZICE_SMENY,
        default='prodej',
        blank=True,
        verbose_name='Pozice na směně',
    )
    poznamka = models.TextField(blank=True, null=True)
    aktivni = models.BooleanField(default=True)
    vytvoreno = SafeDateTimeField(auto_now_add=True)
    upraveno = SafeDateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'WEB_SMENY'
        verbose_name = 'Směna'
        verbose_name_plural = 'Směny'
        ordering = ['-datum', 'cas_od']
    
    def __str__(self):
        store = self.prodejna or '—'
        return f"{self.user.prijmeni} - {store} - {self.datum}"

    @property
    def je_absence(self):
        return self.typ_smeny in ('dovolena', 'nemoc')

    @property
    def je_domaci_prodejna(self):
        """Kontroluje, zda je směna na domácí prodejně prodejce"""
        if not self.prodejna_id:
            return True
        return self.prodejna.id == self.user.prodejna_id
    
    @property
    def delka_smeny_hodin(self):
        """Vypočítá délku směny v hodinách"""
        if self.typ_smeny != 'prace':
            return 0
        
        from datetime import datetime, timedelta
        cas_od_dt = datetime.combine(self.datum, self.cas_od)
        cas_do_dt = datetime.combine(self.datum, self.cas_do)
        
        # Pokud končí později než začíná (přes půlnoc)
        if cas_do_dt < cas_od_dt:
            cas_do_dt += timedelta(days=1)
        
        rozdil = cas_do_dt - cas_od_dt
        return round(rozdil.total_seconds() / 3600, 2)


class SmenaDochazka(models.Model):
    """Model pro evidenci docházky - check-in/out/pauzy"""
    
    TYP_AKCE = [
        ('prichod', 'Příchod'),
        ('odchod', 'Odchod'),
        ('pauza_start', 'Začátek pauzy'),
        ('pauza_konec', 'Konec pauzy'),
    ]
    
    smena = models.ForeignKey(Smena, on_delete=models.CASCADE, related_name='dochazka')
    typ_akce = models.CharField(max_length=20, choices=TYP_AKCE)
    cas = SafeDateTimeField()
    poznamka = models.TextField(blank=True, null=True)
    vytvoreno = SafeDateTimeField(auto_now_add=True)
    
    class Meta:
        db_table = 'WEB_SMENY_DOCHAZKA'
        verbose_name = 'Docházka'
        verbose_name_plural = 'Docházka'
        ordering = ['cas']
    
    def __str__(self):
        return f"{self.smena.user.prijmeni} - {self.get_typ_akce_display()} - {self.cas.strftime('%H:%M')}"


class SmenaStatistiky(models.Model):
    """Model pro měsíční statistiky směn (pro rychlejší načítání)"""
    
    user = models.ForeignKey(WebUser, on_delete=models.CASCADE, related_name='smena_statistiky')
    mesic = models.DateField()  # První den měsíce
    pocet_hodin_naplanovanych = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    pocet_hodin_odpracovanych = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    pocet_hodin_dovolene = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    pocet_hodin_pauz = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    pocet_presasu = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    posledni_aktualizace = SafeDateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'WEB_SMENY_STATISTIKY'
        verbose_name = 'Statistiky směn'
        verbose_name_plural = 'Statistiky směn'
        unique_together = ['user', 'mesic']
        ordering = ['-mesic']
    
    def __str__(self):
        return f"{self.user.prijmeni} - {self.mesic.strftime('%m/%Y')}"


class MzdovaOdmenaMesic(models.Model):
    """Měsíční variabilní odměna přiřazená administrátorem (body)."""

    user = models.ForeignKey(WebUser, on_delete=models.CASCADE, related_name='mzda_odmeny_mesic')
    mesic = models.DateField(verbose_name="Měsíc (první den)")
    castka = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="Odměna (body)")
    poznamka = models.TextField(blank=True, null=True)
    vytvoril = models.ForeignKey(
        WebUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='vytvorene_mzda_odmeny',
        verbose_name='Zadal',
    )
    vytvoreno = SafeDateTimeField(auto_now_add=True)
    upraveno = SafeDateTimeField(auto_now=True)

    class Meta:
        db_table = 'WEB_MZDOVAODMENA_MESIC'
        verbose_name = 'Měsíční odměna'
        verbose_name_plural = 'Měsíční odměny'
        ordering = ['mesic', 'vytvoreno']

    def __str__(self):
        return f"{self.user_id} – {self.mesic.strftime('%m/%Y')}: {self.castka} bodů"


class MzdovaPenalizaceMesic(models.Model):
    """Srážka z provize za měsíc – procenta z hrubé provize nebo fixní body."""

    TYP_PROCENTA = 'procenta'
    TYP_FIXNI = 'fixni'
    TYP_CHOICES = [
        (TYP_PROCENTA, 'Procenta z provize'),
        (TYP_FIXNI, 'Fixní body'),
    ]

    user = models.ForeignKey(WebUser, on_delete=models.CASCADE, related_name='mzda_penalizace_mesic')
    mesic = models.DateField(verbose_name="Měsíc (první den)")
    duvod = models.TextField(verbose_name="Důvod srážky")
    typ = models.CharField(
        max_length=16,
        choices=TYP_CHOICES,
        default=TYP_PROCENTA,
        verbose_name="Typ srážky",
    )
    hodnota = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=10,
        verbose_name="Hodnota (%, nebo body)",
    )
    vytvoril = models.ForeignKey(
        WebUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='vytvorene_mzda_penalizace',
        verbose_name='Zadal',
    )
    vytvoreno = SafeDateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'WEB_MZDOVA_PENALIZACE_MESIC'
        verbose_name = 'Měsíční penalizace'
        verbose_name_plural = 'Měsíční penalizace'
        ordering = ['mesic', 'vytvoreno']

    def __str__(self):
        if self.typ == self.TYP_FIXNI:
            return f"{self.user_id} – {self.mesic.strftime('%m/%Y')}: −{self.hodnota} b ({self.duvod[:40]})"
        return f"{self.user_id} – {self.mesic.strftime('%m/%Y')}: −{self.hodnota} % ({self.duvod[:40]})"


class MzdovyStit(models.Model):
    """Jednorázový štít. Zruší první srážku 10 % z provize."""

    user = models.ForeignKey(WebUser, on_delete=models.CASCADE, related_name='mzda_stity')
    vytvoril = models.ForeignKey(
        WebUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='vytvorene_mzda_stity',
        verbose_name='Zadal',
    )
    vytvoreno = SafeDateTimeField(auto_now_add=True)
    penalizace = models.OneToOneField(
        MzdovaPenalizaceMesic,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='stit',
        verbose_name='Spotřebováno na srážku',
    )

    class Meta:
        db_table = 'WEB_MZDOVY_STIT'
        verbose_name = 'Štít proti srážce 10 %'
        verbose_name_plural = 'Štíty proti srážce 10 %'
        ordering = ['vytvoreno']

    def __str__(self):
        stav = 'použit' if self.penalizace_id else 'volný'
        return f'{self.user_id} – štít {stav}'


class ProdejnaPohybUdalost(models.Model):
    """Pilot: signál pohyb / klid z brány v LAN (bez uložení obrazu)."""

    prodejna = models.ForeignKey(
        'stores.Prodejna',
        on_delete=models.CASCADE,
        related_name='pohyb_udalosti',
    )
    pohyb = models.BooleanField(verbose_name='Detekován pohyb')
    cas = SafeDateTimeField(db_index=True)
    zdroj = models.CharField(max_length=32, default='gateway')
    vytvoreno = SafeDateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'WEB_PRODEJNA_POHYB_UDALOST'
        verbose_name = 'Pohyb na prodejně'
        verbose_name_plural = 'Pohyb na prodejnách'
        ordering = ['-cas']
        indexes = [
            models.Index(fields=['prodejna', '-cas'], name='idx_pohyb_prodejna_cas'),
        ]

    def __str__(self):
        st = 'pohyb' if self.pohyb else 'klid'
        return f'{self.prodejna_id} – {st} – {self.cas}'


class PrumerMzdyMesicOverride(models.Model):
    """Ruční hodiny (a volitelně fixní výplata) pro průměr dovolené – náhrada JSON override."""

    id = models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')
    user = models.ForeignKey(
        WebUser, on_delete=models.CASCADE, related_name='prumer_mzdy_overrides',
    )
    rok = models.PositiveSmallIntegerField()
    mesic = models.PositiveSmallIntegerField()
    odpracovano_h = models.DecimalField(max_digits=7, decimal_places=2)
    fixni_body = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        verbose_name='Fixní výplata za měsíc (body)',
    )
    poznamka = models.TextField(blank=True, default='')
    zmenil = models.ForeignKey(
        WebUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='prumer_mzdy_overrides_zmenil',
    )
    vytvoreno = SafeDateTimeField(auto_now_add=True)
    upraveno = SafeDateTimeField(auto_now=True)

    class Meta:
        db_table = 'WEB_PRUMER_MZDY_OVERRIDE'
        verbose_name = 'Ruční hodiny pro průměr mzdy'
        verbose_name_plural = 'Ruční hodiny pro průměr mzdy'
        unique_together = ['user', 'rok', 'mesic']
        ordering = ['-rok', '-mesic']

    def __str__(self):
        return f'{self.user_id} {self.rok}-{self.mesic:02d}: {self.odpracovano_h} h'


class DovolenaKorekceLog(models.Model):
    """Audit změn admin korekce fondu / čerpání dovolené."""

    id = models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')
    user = models.ForeignKey(
        WebUser, on_delete=models.CASCADE, related_name='dovolena_korekce_logy',
    )
    zmenil = models.ForeignKey(
        WebUser,
        on_delete=models.SET_NULL,
        null=True,
        related_name='dovolena_korekce_provedl',
    )
    fond_extra_h_pred = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    fond_extra_h_po = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    korekce_cerpano_h_pred = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    korekce_cerpano_h_po = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    poznamka = models.TextField(blank=True, default='')
    vytvoreno = SafeDateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'WEB_DOVOLENA_KOREKCE_LOG'
        verbose_name = 'Log korekce dovolené'
        verbose_name_plural = 'Logy korekcí dovolené'
        ordering = ['-vytvoreno']

    def __str__(self):
        return f'{self.user_id} – {self.vytvoreno:%Y-%m-%d %H:%M}'


class PrumerMzdyMesicOverrideLog(models.Model):
    """Audit změn ručních hodin pro průměr mzdy."""

    AKCE = [
        ('create', 'Vytvoření'),
        ('update', 'Úprava'),
        ('delete', 'Smazání'),
    ]

    id = models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')
    user = models.ForeignKey(
        WebUser, on_delete=models.CASCADE, related_name='prumer_mzdy_override_logy',
    )
    zmenil = models.ForeignKey(
        WebUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='prumer_mzdy_override_logy_provedl',
    )
    override = models.ForeignKey(
        PrumerMzdyMesicOverride,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_logy',
    )
    akce = models.CharField(max_length=20, choices=AKCE)
    rok = models.PositiveSmallIntegerField()
    mesic = models.PositiveSmallIntegerField()
    odpracovano_h_pred = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    odpracovano_h_po = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    fixni_body_pred = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    fixni_body_po = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    poznamka = models.TextField(blank=True, default='')
    vytvoreno = SafeDateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'WEB_PRUMER_MZDY_OVERRIDE_LOG'
        verbose_name = 'Log ručních hodin'
        verbose_name_plural = 'Logy ručních hodin'
        ordering = ['-vytvoreno']

    def __str__(self):
        return f'{self.user_id} {self.rok}-{self.mesic:02d} {self.akce}'


class VyjezdNavrh(models.Model):
    """Návrh dvou směn měsíčně na jiné prodejně. Potvrzení teprve založí směnu."""

    STAV_NAVRH = 'navrh'
    STAV_POTVRZENO = 'potvrzeno'
    STAV_ZRUSENO = 'zruseno'
    STAV_CHOICES = [
        (STAV_NAVRH, 'Návrh'),
        (STAV_POTVRZENO, 'Potvrzeno'),
        (STAV_ZRUSENO, 'Zrušeno'),
    ]

    TYP_PRODEJNA = 'prodejna'
    TYP_SERVIS_ZAUCENI = 'servis_zauceni'
    TYP_CHOICES = [
        (TYP_PRODEJNA, 'Výjezd na prodejnu'),
        (TYP_SERVIS_ZAUCENI, 'Zaučování servis'),
    ]

    user = models.ForeignKey(WebUser, on_delete=models.CASCADE, related_name='vyjezd_navrhy')
    mesic = models.DateField(verbose_name='Měsíc (první den)')
    datum = models.DateField()
    prodejna = models.ForeignKey(
        'stores.Prodejna',
        on_delete=models.CASCADE,
        related_name='vyjezd_navrhy',
    )
    typ = models.CharField(
        max_length=20,
        choices=TYP_CHOICES,
        default=TYP_PRODEJNA,
        verbose_name='Typ výjezdu',
    )
    kapacita = models.ForeignKey(
        'ServisZauceniKapacita',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='navrhy',
        verbose_name='Kapacita zaučování',
    )
    stav = models.CharField(max_length=20, choices=STAV_CHOICES, default=STAV_NAVRH)
    smena = models.ForeignKey(
        Smena,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='vyjezd_navrhy',
    )
    vytvoreno = SafeDateTimeField(auto_now_add=True)
    upraveno = SafeDateTimeField(auto_now=True)
    slack_den_pred_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Slack připomínka den před směnou',
    )

    class Meta:
        db_table = 'WEB_VYJEZD_NAVRH'
        verbose_name = 'Návrh výjezdu'
        verbose_name_plural = 'Návrhy výjezdů'
        ordering = ['mesic', 'user_id', 'datum']

    def __str__(self):
        return f'{self.user_id} {self.datum} → {self.prodejna_id} ({self.stav}/{self.typ})'


class ServisZauceniKapacita(models.Model):
    """Volný den zaučování servisu (Globus / Zlín) – zakládá vedoucí prodejny / admin."""

    datum = models.DateField()
    prodejna = models.ForeignKey(
        'stores.Prodejna',
        on_delete=models.CASCADE,
        related_name='servis_zauceni_kapacity',
    )
    kapacita = models.PositiveSmallIntegerField(default=1)
    zaucovatel = models.ForeignKey(
        WebUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='servis_zauceni_jako_zaucovatel',
        verbose_name='Kdo zaučuje',
    )
    vytvoril = models.ForeignKey(
        WebUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='servis_zauceni_kapacity',
    )
    aktivni = models.BooleanField(default=True)
    vytvoreno = SafeDateTimeField(auto_now_add=True)
    upraveno = SafeDateTimeField(auto_now=True)

    class Meta:
        db_table = 'WEB_SERVIS_ZAUCENI_KAPACITA'
        verbose_name = 'Kapacita zaučování servis'
        verbose_name_plural = 'Kapacity zaučování servis'
        ordering = ['datum']
        constraints = [
            models.UniqueConstraint(
                fields=['prodejna', 'datum'],
                name='uniq_servis_zauceni_prodejna_datum',
            ),
        ]

    def __str__(self):
        return f'{self.datum} {self.prodejna_id} (kap {self.kapacita})'


class VyjezdNotifikace(models.Model):
    """In-app upozornění prodejci na navržené směny jinde."""

    user = models.ForeignKey(WebUser, on_delete=models.CASCADE, related_name='vyjezd_notifikace')
    mesic = models.DateField(verbose_name='Měsíc (první den)')
    message = models.CharField(max_length=400)
    created_at = SafeDateTimeField(auto_now_add=True)
    read_at = SafeDateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'WEB_VYJEZD_NOTIFIKACE'
        verbose_name = 'Notifikace výjezdu'
        verbose_name_plural = 'Notifikace výjezdů'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user_id} {self.mesic}'
