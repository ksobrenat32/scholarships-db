"""
Views for the becas_sntsa app.

This file contains the view functions that handle requests and responses for the scholarship application system.
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm, PasswordChangeForm
from django.contrib.auth.models import User
from django.contrib.auth import login, logout
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.contrib.auth.decorators import login_required
from becas_sntsa.forms import (
    validar_curp,
    TrabajadorCreateForm, BecarioCreateForm,
    SolicitudAprovechamientoCreateForm, SolicitudExcelenciaCreateForm,
    SolicitudEspecialCreateForm, TrabajadorEditForm, BecarioEditForm,
)
from becas_sntsa.models import (
    Trabajador, Becario, Solicitud, SolicitudAprovechamiento,
    SolicitudExcelencia, SolicitudEspecial,
)
from django.http import HttpResponseForbidden, FileResponse, HttpResponse
from django.contrib.sites.shortcuts import get_current_site
from django.core.cache import cache
from django.utils.http import urlsafe_base64_encode, urlsafe_base64_decode
from django.utils.encoding import force_bytes, force_str
from django.contrib.auth.tokens import default_token_generator
from django.template.loader import render_to_string
from django.core.mail import EmailMessage
from django.conf import settings
import logging
import os
import smtplib

logger = logging.getLogger(__name__)


def trabajador_required(view_func):
    """
    Decorator to ensure that the user has a linked 'Trabajador' profile.

    If the user is authenticated but does not have a 'Trabajador' profile,
    they are redirected to the 'create_trabajador' page.

    Args:
        view_func (function): The view function to be decorated.

    Returns:
        function: The wrapped view function.
    """
    def _wrapped_view_func(request, *args, **kwargs):
        if request.user.is_authenticated:
            try:
                request.user.trabajador
            except Trabajador.DoesNotExist:
                return redirect('create_trabajador')
        return view_func(request, *args, **kwargs)
    return _wrapped_view_func


def approved_required(view_func):
    """
    Decorator to ensure that the user's 'Trabajador' profile has been approved.

    If the user's profile is not approved, they are shown a page indicating
    that they are waiting for verification.

    Args:
        view_func (function): The view function to be decorated.

    Returns:
        function: The wrapped view function.
    """
    def _wrapped_view_func(request, *args, **kwargs):
        if request.user.is_authenticated:
            try:
                trabajador = request.user.trabajador
                if not trabajador.aprobado:
                    return render(request, 'espera_verificacion.html', {'user': request.user})
            except Trabajador.DoesNotExist:
                return redirect('create_trabajador')
        return view_func(request, *args, **kwargs)
    return _wrapped_view_func


def home(request):
    """
    Renders the home page.

    Args:
        request (HttpRequest): The request object.

    Returns:
        HttpResponse: The rendered home page.
    """
    return render(request, 'home.html')


def signup(request):
    """
    Handles user registration.

    On GET, it displays the registration form.
    On POST, it validates the form and creates a new user.

    Args:
        request (HttpRequest): The request object.

    Returns:
        HttpResponse: The rendered registration page or a redirect to the
                      'create_trabajador' page.
    """
    if request.method == 'GET':
        return render(request, 'signup.html', {'form': UserCreationForm()})

    form = UserCreationForm(request.POST)
    try:
        validar_curp(request.POST.get('username', ''))
    except ValidationError:
        form.add_error('username', 'Formato de CURP inválido')
    if form.is_valid():
        user = form.save()
        login(request, user)
        return redirect('create_trabajador')
    return render(request, 'signup.html', {'form': form})


def signout(request):
    """
    Logs the user out and redirects to the home page.

    Args:
        request (HttpRequest): The request object.

    Returns:
        HttpResponseRedirect: A redirect to the home page.
    """
    logout(request)
    return redirect('home')


# shortcut: default cache is per worker; use a shared cache backend if the
# limit must apply across gunicorn workers.
LOGIN_MAX_ATTEMPTS = 5
LOGIN_LOCKOUT_SECONDS = 15 * 60


def _login_attempt_keys(request):
    keys = ['login_fail_ip:%s' % request.META.get('REMOTE_ADDR', '')]
    username = request.POST.get('username', '')
    if username:
        keys.append('login_fail_user:%s' % username)
    return keys


def _login_blocked(keys):
    return any(cache.get(key, 0) >= LOGIN_MAX_ATTEMPTS for key in keys)


def _record_login_failure(keys):
    for key in keys:
        if not cache.add(key, 1, LOGIN_LOCKOUT_SECONDS):
            try:
                cache.incr(key)
            except ValueError:
                cache.set(key, 1, LOGIN_LOCKOUT_SECONDS)


def signin(request):
    """
    Handles user login.

    On GET, it displays the login form.
    On POST, it authenticates the user and logs them in.

    Args:
        request (HttpRequest): The request object.

    Returns:
        HttpResponse: The rendered login page or a redirect to the 'becas' page.
    """
    if request.method == 'GET':
        return render(request, 'signin.html', {'form': AuthenticationForm()})

    attempt_keys = _login_attempt_keys(request)
    if _login_blocked(attempt_keys):
        return render(request, 'signin.html', {
            'form': AuthenticationForm(),
            'error': 'Demasiados intentos. Inténtalo de nuevo en 15 minutos.',
        })

    form = AuthenticationForm(request, data=request.POST)
    if form.is_valid():
        cache.delete('login_fail_user:%s' % request.POST.get('username', ''))
        login(request, form.get_user())
        return redirect('becas')

    _record_login_failure(attempt_keys)

    # Give inactive accounts a way to get a fresh activation link.
    resend_message = None
    inactive_user = User.objects.filter(
        username=request.POST.get('username', ''), is_active=False).first()
    trabajador = getattr(inactive_user, 'trabajador', None)
    if trabajador and inactive_user.check_password(
            request.POST.get('password', '')):
        try:
            _send_activation_email(
                request, inactive_user, trabajador.correo)
            resend_message = 'Te enviamos un nuevo correo de activación.'
        except (smtplib.SMTPException, OSError):
            logger.exception(
                "No se pudo reenviar correo de verificación para usuario_id=%s",
                inactive_user.pk
            )
            resend_message = (
                'No pudimos enviar el correo de activación. '
                'Por favor, inténtalo más tarde.')
    return render(request, 'signin.html', {
        'form': form,
        'resend_message': resend_message,
    })


@login_required
@trabajador_required
def becas(request):
    """
    Renders the main scholarship page.

    Args:
        request (HttpRequest): The request object.

    Returns:
        HttpResponse: The rendered scholarship page.
    """
    return render(request, 'becas.html')


def _send_activation_email(request, user, to_email):
    """Sends (or resends) the email verification link."""
    current_site = get_current_site(request)
    message = render_to_string('verificar_correo.html', {
        'user': user,
        'domain': current_site.domain,
        'protocol': request.scheme,
        'uid': urlsafe_base64_encode(force_bytes(user.pk)),
        'token': default_token_generator.make_token(user),
    })
    EmailMessage(
        'Verifica tu cuenta - Becas SNTSA.', message, to=[to_email]
    ).send()


@login_required
def create_trabajador(request):
    """
    Handles the creation of a 'Trabajador' profile.

    On GET, it displays the form to create a profile.
    On POST, it validates the form and creates the profile.

    Args:
        request (HttpRequest): The request object.

    Returns:
        HttpResponse: The rendered form page or a redirect to the 'becas' page.
    """
    if getattr(request.user, 'trabajador', None):
        return redirect('becas')

    if request.method == 'GET':
        return render(request, 'create_trabajador.html', {'form': TrabajadorCreateForm()})
    elif request.method == 'POST':
        try:
            form = TrabajadorCreateForm(request.POST, request.FILES)
            if form.is_valid():
                trabajador = form.save(commit=False)
                user = User.objects.get(
                    username=request.user.username)
                trabajador.usuario = user
                trabajador.save()

                # Make the user inactive until they verify email
                user.email = trabajador.correo
                user.is_active = False
                user.save()

                # Generate email verification token and send mail
                try:
                    _send_activation_email(
                        request, user, trabajador.correo)
                except (smtplib.SMTPException, OSError):
                    logger.exception(
                        "No se pudo enviar correo de verificación para usuario_id=%s",
                        user.pk
                    )
                    user.is_active = True
                    user.save()
                    trabajador.delete()
                    return render(request, 'create_trabajador.html', {
                        'form': TrabajadorCreateForm(),
                        'error': 'Error al enviar el correo de verificación. Por favor, inténtalo más tarde.'
                    })

                logout(request)
                return render(request, 'espera_verificacion_email.html')
            else:
                print('Form errors: ', form.errors)
                return render(request, 'create_trabajador.html', {'form': form})
        except ValueError:
            return render(request, 'create_trabajador.html', {
                'form': TrabajadorCreateForm(),
                'error': 'Existe un error en los datos ingresados'
            })
        except IntegrityError:
            return render(request, 'create_trabajador.html', {
                'form': TrabajadorCreateForm(),
                'error': 'El trabajador ya existe'
            })
        except Exception as e:
            print('Exception: ', e)
            return render(request, 'create_trabajador.html', {
                'form': TrabajadorCreateForm(),
                'error': 'Error al crear el trabajador'
            })


@login_required
@trabajador_required
@approved_required
def create_becario(request):
    """
    Handles the creation of a 'Becario' (scholar) profile.

    On GET, it displays the form to create a profile.
    On POST, it validates the form and creates the profile.

    Args:
        request (HttpRequest): The request object.

    Returns:
        HttpResponse: The rendered form page or a redirect to the home page.
    """
    if request.method == 'GET':
        return render(request, 'create_becario.html', {'form': BecarioCreateForm()})
    elif request.method == 'POST':
        try:
            form = BecarioCreateForm(request.POST, request.FILES)
            if form.is_valid():
                becario = form.save(commit=False)
                becario.trabajador = User.objects.get(
                    username=request.user.username)
                becario.save()
                return redirect('home')
            else:
                print('Form errors: ', form.errors)
                return render(request, 'create_becario.html', {'form': form})
        except ValueError:
            return render(request, 'create_becario.html', {
                'form': BecarioCreateForm(),
                'error': 'Existe un error en los datos ingresados'
            })
        except IntegrityError:
            return render(request, 'create_becario.html', {
                'form': BecarioCreateForm(),
                'error': 'El becario ya existe'
            })
        except Exception as e:
            print('Exception: ', e)
            return render(request, 'create_becario.html', {
                'form': BecarioCreateForm(),
                'error': 'Error al crear el becario'
            })


@login_required
@trabajador_required
@approved_required
def create_solicitud_aprovechamiento(request):
    """
    Handles the creation of a scholarship application for academic achievement.

    On GET, it displays the application form.
    On POST, it validates the form and creates the application.

    Args:
        request (HttpRequest): The request object.

    Returns:
        HttpResponse: The rendered form page or a redirect to the 'becas' page.
    """
    if request.method == 'GET':
        form = SolicitudAprovechamientoCreateForm(user=request.user)
        return render(request, 'create_solicitud_aprovechamiento.html', {'form': form})
    elif request.method == 'POST':
        form = SolicitudAprovechamientoCreateForm(
            request.POST, request.FILES, user=request.user)
        if form.is_valid():
            solicitud = form.save(commit=False)
            solicitud.becario = form.cleaned_data['becario']
            solicitud.estado = 'R'  # Set default estado to 'Recibida'

            # Check if the becario has any other pending solicitud in estado 'R' or 'P'
            if SolicitudAprovechamiento.objects.filter(becario=solicitud.becario, estado__in=['R', 'P']).exists():
                return render(request, 'create_solicitud_aprovechamiento.html', {
                    'form': form,
                    'error': 'El becario ya tiene una solicitud pendiente en esta categoría.'
                })

            try:
                with transaction.atomic():
                    solicitud.save()
            except IntegrityError:
                # Database rule also blocks a pending application of another type.
                return render(request, 'create_solicitud_aprovechamiento.html', {
                    'form': form,
                    'error': 'El becario ya tiene una solicitud pendiente.'
                })
            return redirect('becas')
        else:
            return render(request, 'create_solicitud_aprovechamiento.html',
                          {'form': form, 'error': 'Error en la solicitud'})


@login_required
@trabajador_required
@approved_required
def create_solicitud_excelencia(request):
    """
    Handles the creation of a scholarship application for academic excellence.

    On GET, it displays the application form.
    On POST, it validates the form and creates the application.

    Args:
        request (HttpRequest): The request object.

    Returns:
        HttpResponse: The rendered form page or a redirect to the 'becas' page.
    """
    if request.method == 'GET':
        form = SolicitudExcelenciaCreateForm(user=request.user)
        return render(request, 'create_solicitud_excelencia.html', {'form': form})
    elif request.method == 'POST':
        form = SolicitudExcelenciaCreateForm(
            request.POST, request.FILES, user=request.user)
        if form.is_valid():
            solicitud = form.save(commit=False)
            solicitud.becario = form.cleaned_data['becario']
            solicitud.estado = 'R'  # Set default estado to 'Recibida'

            # Check if the becario has any other pending solicitud in estado 'R' or 'P'
            if SolicitudExcelencia.objects.filter(becario=solicitud.becario, estado__in=['R', 'P']).exists():
                return render(request, 'create_solicitud_excelencia.html', {
                    'form': form,
                    'error': 'El becario ya tiene una solicitud pendiente en esta categoría.'
                })

            try:
                with transaction.atomic():
                    solicitud.save()
            except IntegrityError:
                # Database rule also blocks a pending application of another type.
                return render(request, 'create_solicitud_excelencia.html', {
                    'form': form,
                    'error': 'El becario ya tiene una solicitud pendiente.'
                })
            return redirect('becas')
        else:
            return render(request, 'create_solicitud_excelencia.html', {
                          'form': form, 'error': 'Error en la solicitud'})


@login_required
@trabajador_required
@approved_required
def create_solicitud_especial(request):
    """
    Handles the creation of a special scholarship application.

    On GET, it displays the application form.
    On POST, it validates the form and creates the application.

    Args:
        request (HttpRequest): The request object.

    Returns:
        HttpResponse: The rendered form page or a redirect to the 'becas' page.
    """
    if request.method == 'GET':
        form = SolicitudEspecialCreateForm(user=request.user)
        return render(request, 'create_solicitud_especial.html', {'form': form})
    elif request.method == 'POST':
        form = SolicitudEspecialCreateForm(
            request.POST, request.FILES, user=request.user)
        if form.is_valid():
            solicitud = form.save(commit=False)
            solicitud.becario = form.cleaned_data['becario']
            solicitud.estado = 'R'  # Set default estado to 'Recibida'

            # Check if the becario has any other pending solicitud in estado 'R' or 'P'
            if SolicitudEspecial.objects.filter(becario=solicitud.becario, estado__in=['R', 'P']).exists():
                return render(request, 'create_solicitud_especial.html', {
                    'form': form,
                    'error': 'El becario ya tiene una solicitud pendiente en esta categoría.'
                })

            try:
                with transaction.atomic():
                    solicitud.save()
            except IntegrityError:
                # Database rule also blocks a pending application of another type.
                return render(request, 'create_solicitud_especial.html', {
                    'form': form,
                    'error': 'El becario ya tiene una solicitud pendiente.'
                })
            return redirect('becas')
        else:
            return render(request, 'create_solicitud_especial.html', {'form': form, 'error': 'Error en la solicitud'})


@login_required
def download_file(request, file_path):
    """
    Handles file downloads, ensuring that only staff users can access them.

    Args:
        request (HttpRequest): The request object.
        file_path (str): The path to the file to be downloaded.

    Returns:
        FileResponse or HttpResponseForbidden: The file to be downloaded or a
                                               forbidden response.
    """
    if not request.user.is_staff:
        # Check if the file belongs to the current user (trabajador, becario, or solicitud)
        allowed = False
        try:
            trabajador = getattr(request.user, 'trabajador', None)
            clean_file_path = file_path.rstrip('/')
            if trabajador:
                # Check if it's the trabajador's own file
                if trabajador.talon_pago_archivo and clean_file_path == trabajador.talon_pago_archivo.name:
                    allowed = True

                # Check if it's a file from their becarios
                elif any(
                    clean_file_path in [
                        b.curp_archivo.name if b.curp_archivo else '',
                        b.acta_nacimiento.name if b.acta_nacimiento else '',
                    ]
                    for b in trabajador.usuario.becario_set.all()
                ):
                    allowed = True

                # Check if it's a file from their solicitudes
                else:
                    for becario in trabajador.usuario.becario_set.all():
                        for solicitud in becario.solicitud_set.all():
                            if solicitud.recibo_nomina and clean_file_path == solicitud.recibo_nomina.name:
                                allowed = True
                            if solicitud.ine and clean_file_path == solicitud.ine.name:
                                allowed = True

                            # Check subclasses explicitly
                            if (
                                hasattr(solicitud, 'solicitudaprovechamiento')
                                and solicitud.solicitudaprovechamiento.boleta
                                and clean_file_path == solicitud.solicitudaprovechamiento.boleta.name
                            ):
                                allowed = True
                            elif (
                                hasattr(solicitud, 'solicitudexcelencia')
                                and solicitud.solicitudexcelencia.boleta
                                and clean_file_path == solicitud.solicitudexcelencia.boleta.name
                            ):
                                allowed = True
                            elif hasattr(solicitud, 'solicitudespecial'):
                                especial = solicitud.solicitudespecial
                                if (
                                    (especial.certificado_medico
                                     and clean_file_path == especial.certificado_medico.name)
                                    or (especial.certificado_escolar
                                        and clean_file_path == especial.certificado_escolar.name)
                                ):
                                    allowed = True
        except Exception:
            pass

        if not allowed:
            return HttpResponseForbidden("You do not have permission to access this file.")

    normalized_path = os.path.normpath(file_path)
    file_full_path = os.path.join(settings.MEDIA_ROOT, normalized_path)

    # Resolve the real path to prevent directory traversal
    real_path = os.path.realpath(file_full_path)

    if not real_path.startswith(os.path.realpath(settings.MEDIA_ROOT)):
        return HttpResponseForbidden("Invalid file path.")

    if os.path.exists(real_path):
        return FileResponse(
            open(real_path, 'rb'),
            as_attachment=True,
            filename=os.path.basename(real_path),
        )
    else:
        return HttpResponseForbidden("File not found.")


@login_required
@trabajador_required
@approved_required
def ver_becarios(request):
    """
    Displays a list of scholars associated with the current user.

    Args:
        request (HttpRequest): The request object.

    Returns:
        HttpResponse: The rendered page with the list of scholars.
    """
    becarios = Becario.objects.filter(trabajador=request.user)
    return render(request, 'ver_becarios.html', {'becarios': becarios})


@login_required
@trabajador_required
@approved_required
def ver_solicitudes(request):
    """
    Displays a list of scholarship applications associated with the current user.

    Args:
        request (HttpRequest): The request object.

    Returns:
        HttpResponse: The rendered page with the list of applications.
    """
    solicitudes_normales = SolicitudAprovechamiento.objects.filter(
        becario__trabajador=request.user)
    solicitudes_excelencia = SolicitudExcelencia.objects.filter(
        becario__trabajador=request.user)
    solicitudes_especiales = SolicitudEspecial.objects.filter(
        becario__trabajador=request.user)
    return render(request, 'ver_solicitudes.html', {
        'solicitudes_aprovechamiento': solicitudes_normales,
        'solicitudes_excelencia': solicitudes_excelencia,
        'solicitudes_especiales': solicitudes_especiales
    })


def _old_file_refs(instance, field_names):
    return [
        (field_name, getattr(instance, field_name).storage,
         getattr(instance, field_name).name)
        for field_name in field_names
        if getattr(instance, field_name)
    ]


def _delete_replaced_files(instance, old_files):
    for field_name, storage, old_name in old_files:
        if getattr(instance, field_name).name != old_name:
            storage.delete(old_name)


@login_required
@trabajador_required
def editar_usuario(request):
    """
    Handles the editing of a user's 'Trabajador' profile.

    On GET, it displays the form to edit the profile.
    On POST, it validates the form and updates the profile.

    Args:
        request (HttpRequest): The request object.

    Returns:
        HttpResponse: The rendered form page or a redirect to the 'becas' page.
    """
    trabajador = request.user.trabajador
    if request.method == 'GET':
        form = TrabajadorEditForm(instance=trabajador)
        return render(request, 'editar_usuario.html', {'form': form})
    elif request.method == 'POST':
        old_email = trabajador.correo
        old_files = _old_file_refs(trabajador, ['talon_pago_archivo'])
        form = TrabajadorEditForm(
            request.POST, request.FILES, instance=trabajador)
        if form.is_valid():
            trabajador = form.save(commit=False)
            new_email = trabajador.correo

            if old_email != new_email:
                # Store pending email server-side before sending verification link
                trabajador.correo = old_email
                trabajador.pending_email = new_email
                trabajador.save()
                _delete_replaced_files(trabajador, old_files)

                user = request.user

                # Generate email verification token and send mail
                current_site = get_current_site(request)
                mail_subject = 'Confirma tu nuevo correo - Becas SNTSA.'
                message = render_to_string('confirmar_nuevo_correo.html', {
                    'user': user,
                    'domain': current_site.domain,
                    'protocol': request.scheme,
                    'uid': urlsafe_base64_encode(force_bytes(user.pk)),
                    'token': default_token_generator.make_token(user),
                })
                to_email = new_email
                email = EmailMessage(
                    mail_subject, message, to=[to_email]
                )
                try:
                    email.send()
                except (smtplib.SMTPException, OSError):
                    logger.exception(
                        "No se pudo enviar correo de confirmación de email para usuario_id=%s",
                        user.pk
                    )
                    trabajador.pending_email = None
                    trabajador.save()
                    return render(request, 'editar_usuario.html', {
                        'form': form,
                        'error': 'Error al enviar el correo de verificación. Por favor, inténtalo más tarde.'
                    })

                return render(request, 'espera_verificacion_nuevo_email.html')

            trabajador.save()
            _delete_replaced_files(trabajador, old_files)
            return redirect('becas')
        else:
            return render(request, 'editar_usuario.html', {'form': form})


@login_required
def change_password(request):
    """
    Handles the editing of a user's password.
    """
    if request.method == 'POST':
        form = PasswordChangeForm(request.user, request.POST)
        if form.is_valid():
            form.save()
            return redirect('signin')
        else:
            return render(request, 'change_password.html', {'form': form})
    else:
        form = PasswordChangeForm(request.user)
        return render(request, 'change_password.html', {'form': form})


@login_required
@trabajador_required
@approved_required
def editar_becario(request, becario_id):
    """
    Handles the editing of a 'Becario' (scholar) profile.

    On GET, it displays the form to edit the profile.
    On POST, it validates the form and updates the profile.

    Args:
        request (HttpRequest): The request object.
        becario_id (int): The ID of the scholar to be edited.

    Returns:
        HttpResponse: The rendered form page or a redirect to the 'ver_becarios' page.
    """
    becario = get_object_or_404(Becario, id=becario_id, trabajador=request.user)

    # Check for valid solicitudes
    valid_solicitudes = Solicitud.objects.filter(
        becario=becario, estado__in=['R', 'P', 'T']).exists()
    if valid_solicitudes:
        return render(request, 'editar_becario.html', {
            'error': (
                'Este becario tiene una solicitud en curso o aprobada. '
                'No se puede editar. Por favor, crea un nuevo becario si es necesario.'
            ),
        })

    if request.method == 'GET':
        form = BecarioEditForm(instance=becario)
        return render(request, 'editar_becario.html', {'form': form, 'becario': becario})
    elif request.method == 'POST':
        old_files = _old_file_refs(
            becario, ['curp_archivo', 'acta_nacimiento'])
        form = BecarioEditForm(request.POST, request.FILES, instance=becario)
        if form.is_valid():
            form.save()
            _delete_replaced_files(becario, old_files)
            return redirect('ver_becarios')
        else:
            return render(request, 'editar_becario.html', {'form': form, 'becario': becario})


def activate(request, uidb64, token):
    """
    Activates the user's account by verifying their email link.
    """
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None
    if user is not None and default_token_generator.check_token(user, token):
        user.is_active = True
        user.save()
        login(request, user)
        return redirect('becas')
    else:
        return HttpResponse('El enlace de confirmación es inválido o ha expirado.')


def confirm_email_change(request, uidb64, token):
    """
    Activates the user's new email by verifying their email link.
    """
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    if user is not None and default_token_generator.check_token(user, token):
        try:
            trabajador = user.trabajador
            new_email = trabajador.pending_email
            if not new_email:
                return HttpResponse('No hay un cambio de correo pendiente.')
            user.email = new_email
            user.save()
            trabajador.correo = new_email
            trabajador.pending_email = None
            trabajador.save()
            return render(request, 'email_cambiado_exito.html')
        except Trabajador.DoesNotExist:
            return HttpResponse('Error al procesar el cambio de correo.')
    else:
        return HttpResponse('El enlace de confirmación es inválido o ha expirado.')
