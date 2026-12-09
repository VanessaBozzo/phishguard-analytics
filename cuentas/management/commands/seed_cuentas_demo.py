from django.core.management.base import BaseCommand
from django.db import transaction

from cuentas.models import Area, Permiso, Rol, RolPermiso, Usuario


class Command(BaseCommand):
    help = 'Crea datos de demostración iniciales para áreas, roles, permisos y usuarios de cuentas (KAN-42 / ACT-031).'

    @transaction.atomic
    def handle(self, *args, **options):
        areas_data = [
            ('Operaciones', True),
            ('Logística', True),
            ('Administración', True),
            ('TI y Ciberseguridad', True),
            ('Gerencia', True),
        ]
        areas = {}
        for nombre, activa in areas_data:
            area_obj, _ = Area.objects.get_or_create(
                nombre=nombre,
                defaults={'activa': activa},
            )
            if area_obj.activa != activa:
                area_obj.activa = activa
                area_obj.save(update_fields=['activa'])
            areas[nombre] = area_obj

        roles_data = [
            (Usuario.ROL_COLABORADOR, 'Reporte de correos sospechosos y seguimiento de casos propios'),
            (Usuario.ROL_ANALISTA, 'Triaje preliminar, atención, solicitud de antecedentes y cierre de casos'),
            (Usuario.ROL_GERENCIA, 'Consulta de indicadores consolidados y exportaciones sin datos sensibles'),
            (Usuario.ROL_SUPERADMIN, 'Administración de cuentas, áreas, permisos y suplencias temporales'),
        ]
        roles = {}
        for nombre_rol, descripcion in roles_data:
            rol_obj, _ = Rol.objects.get_or_create(
                nombre=nombre_rol,
                defaults={'descripcion': descripcion},
            )
            if rol_obj.descripcion != descripcion:
                rol_obj.descripcion = descripcion
                rol_obj.save(update_fields=['descripcion'])
            roles[nombre_rol] = rol_obj

        permisos_data = [
            ('casos.reportar_correo', 'Reportar correo sospechoso mediante texto pegado'),
            ('casos.ver_propios', 'Consultar propios reportes y aportar antecedentes'),
            ('casos.bandeja_atencion', 'Atender, transferir y resolver casos en bandeja de análisis'),
            ('casos.indicadores', 'Consultar indicadores y exportar reportes agregados'),
            ('cuentas.administrar', 'Gestionar cuentas, áreas, permisos y suplencias'),
        ]
        permisos = {}
        for codigo, descripcion in permisos_data:
            perm_obj, _ = Permiso.objects.get_or_create(
                codigo=codigo,
                defaults={'descripcion': descripcion},
            )
            if perm_obj.descripcion != descripcion:
                perm_obj.descripcion = descripcion
                perm_obj.save(update_fields=['descripcion'])
            permisos[codigo] = perm_obj

        matriz_rol_permiso = [
            (Usuario.ROL_COLABORADOR, 'casos.reportar_correo'),
            (Usuario.ROL_COLABORADOR, 'casos.ver_propios'),
            (Usuario.ROL_ANALISTA, 'casos.bandeja_atencion'),
            (Usuario.ROL_ANALISTA, 'casos.ver_propios'),
            (Usuario.ROL_GERENCIA, 'casos.indicadores'),
            (Usuario.ROL_SUPERADMIN, 'cuentas.administrar'),
            (Usuario.ROL_SUPERADMIN, 'casos.indicadores'),
            (Usuario.ROL_SUPERADMIN, 'casos.bandeja_atencion'),
            (Usuario.ROL_SUPERADMIN, 'casos.reportar_correo'),
        ]
        for rol_key, perm_codigo in matriz_rol_permiso:
            RolPermiso.objects.get_or_create(
                rol=roles[rol_key],
                permiso=permisos[perm_codigo],
            )

        usuarios_demo = [
            {
                'email': 'superadmin.demo@solucioneslogisticas.cl',
                'nombre': 'Andrea Soto (Superadmin)',
                'area': areas['TI y Ciberseguridad'],
                'rol_principal': Usuario.ROL_SUPERADMIN,
                'identidad_verificada': True,
                'is_active': True,
                'password': 'DemoPassword2026!',
            },
            {
                'email': 'analista.demo@solucioneslogisticas.cl',
                'nombre': 'Javier Muñoz (Analista)',
                'area': areas['TI y Ciberseguridad'],
                'rol_principal': Usuario.ROL_ANALISTA,
                'identidad_verificada': True,
                'is_active': True,
                'password': 'DemoPassword2026!',
            },
            {
                'email': 'gerencia.demo@solucioneslogisticas.cl',
                'nombre': 'Patricia Silva (Gerencia)',
                'area': areas['Gerencia'],
                'rol_principal': Usuario.ROL_GERENCIA,
                'identidad_verificada': True,
                'is_active': True,
                'password': 'DemoPassword2026!',
            },
            {
                'email': 'colaborador.demo@solucioneslogisticas.cl',
                'nombre': 'Camila Rojas (Colaborador)',
                'area': areas['Operaciones'],
                'rol_principal': Usuario.ROL_COLABORADOR,
                'identidad_verificada': True,
                'is_active': True,
                'password': 'DemoPassword2026!',
            },
            {
                'email': 'pendiente.demo@solucioneslogisticas.cl',
                'nombre': 'Diego Fuentes (Pendiente)',
                'area': areas['Logística'],
                'rol_principal': Usuario.ROL_COLABORADOR,
                'identidad_verificada': False,
                'is_active': False,
                'password': 'DemoPassword2026!',
            },
        ]

        for data in usuarios_demo:
            user_obj, created = Usuario.objects.get_or_create(
                email=data['email'],
                defaults={
                    'nombre': data['nombre'],
                    'area': data['area'],
                    'rol_principal': data['rol_principal'],
                    'identidad_verificada': data['identidad_verificada'],
                    'is_active': data['is_active'],
                },
            )
            if created:
                user_obj.set_password(data['password'])
                user_obj.save()
            else:
                user_obj.nombre = data['nombre']
                user_obj.area = data['area']
                user_obj.rol_principal = data['rol_principal']
                user_obj.identidad_verificada = data['identidad_verificada']
                user_obj.is_active = data['is_active']
                user_obj.save(
                    update_fields=[
                        'nombre',
                        'area',
                        'rol_principal',
                        'identidad_verificada',
                        'is_active',
                    ]
                )

        self.stdout.write(
            self.style.SUCCESS('Datos de demostración de cuentas creados/actualizados correctamente.')
        )