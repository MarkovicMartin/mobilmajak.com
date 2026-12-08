from django.urls import path
from . import views
from . import payroll_views
from . import camera_views
from . import vyjezd_views
from . import servis_zauceni_views

urlpatterns = [
    # Počet směn prodejce na prodejně v měsíci (typ=prace)
    path('count/', views.smeny_count, name='smeny_count'),
    # Seznam a vytvoření směn
    path('', views.smeny_list, name='smeny_list'),
    
    # Hromadné vytvoření směn
    path('bulk-create/', views.smeny_bulk_create, name='smeny_bulk_create'),
    
    # Detail směny (úprava, mazání)
    path('<int:smena_id>/', views.smena_detail, name='smena_detail'),
    
    # Kalendářní data
    path('calendar/', views.kalendar_data, name='kalendar_data'),

    # Návrhy směn na jiné prodejně
    path('vyjezdy/', vyjezd_views.vyjezdy_list, name='vyjezdy_list'),
    path('vyjezdy/moje/', vyjezd_views.vyjezdy_moje, name='vyjezdy_moje'),
    path('vyjezdy/navrhnout/', vyjezd_views.vyjezdy_navrhnout, name='vyjezdy_navrhnout'),
    path('vyjezdy/potvrdit/', vyjezd_views.vyjezdy_potvrdit, name='vyjezdy_potvrdit'),
    path('vyjezdy/notifikace/', vyjezd_views.vyjezd_notifikace, name='vyjezd_notifikace'),
    path('vyjezdy/notifikace/mark-read/', vyjezd_views.vyjezd_notifikace_mark_read, name='vyjezd_notifikace_mark_read'),
    path('vyjezdy/<int:navrh_id>/', vyjezd_views.vyjezd_detail, name='vyjezd_detail'),

    # Zaučování servis Globus
    path('servis-zauceni/kapacity/', servis_zauceni_views.kapacity, name='servis_zauceni_kapacity'),
    path(
        'servis-zauceni/kapacity/<int:kapacita_id>/',
        servis_zauceni_views.kapacita_detail,
        name='servis_zauceni_kapacita_detail',
    ),
    path('servis-zauceni/volne/', servis_zauceni_views.volne, name='servis_zauceni_volne'),
    path(
        'servis-zauceni/zablokovat/',
        servis_zauceni_views.zablokovat_termin,
        name='servis_zauceni_zablokovat',
    ),
    path(
        'servis-zauceni/zrusit/',
        servis_zauceni_views.zrusit_termin,
        name='servis_zauceni_zrusit',
    ),

    # Docházka (check-in/out/pauza)
    path('attendance/', views.dochazka_akce, name='dochazka_akce'),
    
    # Přehled hodin pro uživatele
    path('overview/', views.smeny_prehled, name='smeny_prehled'),
    path('vacation-balance/', views.vacation_balance, name='vacation_balance'),
    path('vacation-overview/', views.vacation_overview, name='vacation_overview'),
    path('vacation-corrections/<int:user_id>/', views.vacation_corrections_update, name='vacation_corrections_update'),
    path('prumer-overrides/', views.prumer_overrides, name='prumer_overrides'),
    path('prumer-overrides/<int:override_id>/', views.prumer_override_detail, name='prumer_override_detail'),
    path('admin-adjustment-audit/', views.admin_adjustment_audit, name='admin_adjustment_audit'),
    
    # Export pro účetní
    path('export/', views.export_smeny, name='export_smeny'),

    # Payroll (ADMIN)
    path('payroll/', payroll_views.payroll_preview, name='payroll_preview'),
    path('payroll/discounted-services/', payroll_views.payroll_discounted_services, name='payroll_discounted_services'),
    path('payroll/dobropisy/', payroll_views.payroll_dobropisy, name='payroll_dobropisy'),
    path('payroll/vydejky/', payroll_views.payroll_vydejky, name='payroll_vydejky'),
    path('payroll/odmena/', payroll_views.payroll_odmena, name='payroll_odmena'),
    path('payroll/penalizace/', payroll_views.payroll_penalizace, name='payroll_penalizace'),
    path('payroll/stit/', payroll_views.payroll_stit, name='payroll_stit'),
    path('payroll/manual-revision/', payroll_views.payroll_manual_revision, name='payroll_manual_revision'),
    path('payroll/merge-manual/', payroll_views.payroll_merge_manual, name='payroll_merge_manual'),
    path('payroll/flexi-sync/', payroll_views.payroll_flexi_sync, name='payroll_flexi_sync'),

    # Docházka log (ADMIN) + stav pro zaměstnance
    path('attendance/log/', payroll_views.attendance_log, name='attendance_log'),
    path('attendance/open/', payroll_views.attendance_open, name='attendance_open'),
    path('attendance/my-status/', payroll_views.attendance_my_status, name='attendance_my_status'),
    path('attendance/absent-stores/', payroll_views.attendance_absent_stores, name='attendance_absent_stores'),
    path('attendance/today-board/', payroll_views.attendance_today_board, name='attendance_today_board'),
    path('camera-events/', camera_views.camera_motion_event, name='camera_motion_event'),
    path(
        'camera-events/hikvision/<int:prodejna_id>/<str:token>/',
        camera_views.camera_hikvision_webhook,
        name='camera_hikvision_webhook',
    ),
] 