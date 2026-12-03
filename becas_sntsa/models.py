"""
Models for the becas_sntsa app.

This file defines the database models for the scholarship application system.
It includes models for workers, scholars, applications, and related data.
"""
import logging
import re
import smtplib
from urllib.parse import urlparse
from django.db import models, transaction
from django.db.models import Q
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from django.conf import settings

# Create your models here.

logger = logging.getLogger(__name__)

MAX_UPLOAD_SIZE = 10 * 1024 * 1024  # 10 MB


def validar_tamano_archivo(archivo):
    # Stored files were checked when uploaded. Skipping them keeps legacy
    # documents (or files missing from storage) from blocking edits.
    if getattr(archivo, '_committed', False):
        return
    if archivo.size > MAX_UPLOAD_SIZE:
        raise ValidationError('El archivo no debe superar los 10 MB.')


def validar_telefono(value):
    if not re.fullmatch(r'[0-9]{10}', value):
        raise ValidationError('El teléfono debe contener 10 dígitos.')


def validar_nombre(value):
    if not re.fullmatch(r"[A-Za-zÁÉÍÓÚÜáéíóúüÑñ' .-]+", value):
        raise ValidationError(
            'Solo se permiten letras, espacios, puntos, guiones y apóstrofes.')


class Seccion(models.Model):
    """
    Represents a worker's section.

    Attributes:
        numero (int): The section number.
    """
    numero = models.IntegerField()

    def __str__(self):
        """
        Returns a string representation of the section.

        Returns:
            str: The section number as a string.
        """
        return str(self.numero)


class Puesto(models.Model):
    """
    Represents a worker's position.

    Attributes:
        clave (str): The position's key or code.
    """
    clave = models.CharField(max_length=8)

    def __str__(self):
        """
        Returns a string representation of the position.

        Returns:
            str: The position's key.
        """
        return self.clave


class Jurisdiccion(models.Model):
    """
    Represents a worker's jurisdiction.

    Attributes:
        clave (str): The jurisdiction's key or code.
    """
    clave = models.CharField(max_length=4)

    def __str__(self):
        """
        Returns a string representation of the jurisdiction.

        Returns:
            str: The jurisdiction's key.
        """
        return self.clave


class LugarAdscripcion(models.Model):
    """
    Represents a worker's place of assignment.

    Attributes:
        alias (str, optional): An alias for the place of assignment.
        nombre (str): The name of the place of assignment.
    """
    alias = models.CharField(max_length=64, null=True, blank=True)
    nombre = models.CharField(max_length=128)

    def __str__(self):
        """
        Returns a string representation of the place of assignment.

        Returns:
            str: The name of the place of assignment.
        """
        return self.nombre


class Grado(models.Model):
    """
    Represents a scholar's grade level.

    Attributes:
        clave (str): The grade's key or code.
        nombre (str): The name of the grade.
    """
    clave = models.CharField(max_length=4)
    nombre = models.CharField(max_length=64)

    def __str__(self):
        """
        Returns a string representation of the grade.

        Returns:
            str: The grade's key and name.
        """
        return "{} - {}".format(self.clave, self.nombre)


class Trabajador(models.Model):
    """
    Represents a worker who can apply for scholarships for their children.

    Attributes:
        usuario (User): A one-to-one relationship with the User model.
        nombre (str): The worker's first name.
        apellido_paterno (str): The worker's paternal last name.
        apellido_materno (str, optional): The worker's maternal last name.
        talon_pago_archivo (FileField): The worker's payment stub document.
        telefono (str): The worker's phone number.
        correo (EmailField): The worker's email address.
        seccion (Seccion): The worker's section.
        puesto (Puesto): The worker's position.
        jurisdiccion (Jurisdiccion): The worker's jurisdiction.
        lugar_adscripcion (LugarAdscripcion): The worker's place of assignment.
        aprobado (bool): A flag to indicate if the worker has been approved by an admin.
    """
    usuario = models.OneToOneField(User, on_delete=models.CASCADE)

    nombre = models.CharField(max_length=128, validators=[validar_nombre])
    apellido_paterno = models.CharField(
        max_length=128, validators=[validar_nombre])
    apellido_materno = models.CharField(
        max_length=128, null=True, blank=True, validators=[validar_nombre])
    talon_pago_archivo = models.FileField(
        upload_to='talon_pago/', validators=[validar_tamano_archivo])

    telefono = models.CharField(
        max_length=10, validators=[validar_telefono])
    correo = models.EmailField()

    seccion = models.ForeignKey(Seccion, on_delete=models.PROTECT)
    puesto = models.ForeignKey(Puesto, on_delete=models.PROTECT)
    jurisdiccion = models.ForeignKey(Jurisdiccion, on_delete=models.PROTECT)
    lugar_adscripcion = models.ForeignKey(
        LugarAdscripcion, on_delete=models.PROTECT)

    # Campo para verificar si el trabajador ha sido aprobado por el administrador
    aprobado = models.BooleanField(default=False)

    # Campo temporal para correo pendiente de verificación
    pending_email = models.EmailField(null=True, blank=True)

    def save(self, *args, **kwargs):
        send_approval = False
        if self.pk:
            try:
                old = Trabajador.objects.get(pk=self.pk)
                if not old.aprobado and self.aprobado:
                    send_approval = True
            except Trabajador.DoesNotExist:
                pass
        super().save(*args, **kwargs)

        if send_approval:
            _parsed = urlparse(settings.URL)
            domain = _parsed.netloc
            scheme = _parsed.scheme
            subject = '¡Tu perfil ha sido aprobado! - Becas SNTSA'
            message = render_to_string('trabajador_aprobado.html', {
                'trabajador': self,
                'domain': domain,
                'scheme': scheme,
            })

            def send_approval_email():
                try:
                    email = EmailMessage(subject, message, to=[self.correo])
                    email.send()
                except (smtplib.SMTPException, OSError):
                    logger.exception(
                        "No se pudo enviar correo de aprobación para trabajador_id=%s",
                        self.pk
                    )

            transaction.on_commit(send_approval_email)

    def __str__(self):
        """
        Returns a string representation of the worker.

        Returns:
            str: The worker's username.
        """
        return "{}".format(self.usuario.username)


class Becario(models.Model):
    """
    Represents a scholar (a worker's child) who is the beneficiary of a scholarship.

    Attributes:
        trabajador (User): The worker associated with the scholar.
        nombre (str): The scholar's first name.
        apellido_paterno (str): The scholar's paternal last name.
        apellido_materno (str, optional): The scholar's maternal last name.
        curp (str): The scholar's CURP.
        curp_archivo (FileField): The scholar's CURP document.
        acta_nacimiento (FileField): The scholar's birth certificate.
    """
    trabajador = models.ForeignKey(User, on_delete=models.CASCADE)

    nombre = models.CharField(max_length=128, validators=[validar_nombre])
    apellido_paterno = models.CharField(
        max_length=128, validators=[validar_nombre])
    apellido_materno = models.CharField(
        max_length=128, null=True, blank=True, validators=[validar_nombre])
    curp = models.CharField(max_length=18, unique=True)
    curp_archivo = models.FileField(
        upload_to='curp/', validators=[validar_tamano_archivo])

    acta_nacimiento = models.FileField(
        upload_to='acta_nacimiento/', validators=[validar_tamano_archivo])

    def __str__(self):
        """
        Returns a string representation of the scholar.

        Returns:
            str: The scholar's CURP.
        """
        return "{}".format(self.curp)


class Solicitud(models.Model):
    """
    Represents a scholarship application.

    This is a base class for different types of scholarship applications.

    Attributes:
        becario (Becario): The scholar for whom the application is made.
        fecha_solicitud (DateField): The date the application was submitted.
        recibo_nomina (FileField): The worker's payroll receipt.
        ine (FileField): The worker's INE document.
        estado (str): The status of the application.
        notas (TextField, optional): Notes about the application.
    """
    becario = models.ForeignKey(Becario, on_delete=models.CASCADE)
    # Added automatically
    fecha_solicitud = models.DateField(default=timezone.now)
    # Of the Trabajador
    recibo_nomina = models.FileField(
        upload_to='recibo_nomina/', validators=[validar_tamano_archivo])
    # Of the Trabajador
    ine = models.FileField(
        upload_to='ine/', validators=[validar_tamano_archivo])
    ESTADO_CHOICES = [
        ('R', 'Solicitud recibida'),
        ('E', 'Error en documentos, revisar notas'),
        ('P', 'Solicitud recibida y en espera de sorteo'),
        ('T', 'Beca otorgada'),
        ('F', 'Beca no otorgada'),
    ]
    estado = models.CharField(
        max_length=1, choices=ESTADO_CHOICES, default='R')
    notas = models.TextField(null=True, blank=True)

    def save(self, *args, **kwargs):
        send_status_update = False
        if self.pk:
            try:
                old = Solicitud.objects.get(pk=self.pk)
                if old.estado != self.estado or old.notas != self.notas:
                    send_status_update = True
            except Solicitud.DoesNotExist:
                pass
        super().save(*args, **kwargs)

        if send_status_update:
            _parsed = urlparse(settings.URL)
            domain = _parsed.netloc
            scheme = _parsed.scheme
            subject = 'Actualización en tu solicitud de beca - Becas SNTSA'
            trabajador_obj = self.becario.trabajador.trabajador
            message = render_to_string('estado_solicitud.html', {
                'trabajador': trabajador_obj,
                'becario': self.becario,
                'solicitud': self,
                'domain': domain,
                'scheme': scheme,
            })

            def send_status_email():
                try:
                    email = EmailMessage(subject, message, to=[trabajador_obj.correo])
                    email.send()
                except (smtplib.SMTPException, OSError):
                    logger.exception(
                        "No se pudo enviar correo de estado para solicitud_id=%s",
                        self.pk
                    )

            transaction.on_commit(send_status_email)

    class Meta:
        """
        Meta options for the Solicitud model.
        """
        constraints = [
            models.UniqueConstraint(
                fields=['becario'],
                condition=Q(estado__in=['R', 'P']),
                name='unique_solicitud_en_espera'
            )
        ]


class SolicitudAprovechamiento(Solicitud):
    """
    Represents a scholarship application for academic achievement.

    Attributes:
        grado (Grado): The scholar's grade level.
        promedio (FloatField): The scholar's average grade.
        boleta (FileField): The scholar's report card.
    """
    grado = models.ForeignKey(Grado, on_delete=models.CASCADE)
    # From 6 to 10
    promedio = models.FloatField()
    boleta = models.FileField(
        upload_to='boleta/', validators=[validar_tamano_archivo])

    def __str__(self):
        """
        Returns a string representation of the application.

        Returns:
            str: A summary of the application.
        """
        return "{} - {} - {}".format(self.becario, self.fecha_solicitud, self.estado)


class SolicitudExcelencia(Solicitud):
    """
    Represents a scholarship application for academic excellence.

    Attributes:
        grado (Grado): The scholar's grade level.
        promedio (FloatField): The scholar's average grade.
        boleta (FileField): The scholar's report card.
        carrera (str): The scholar's field of study.
    """
    grado = models.ForeignKey(Grado, on_delete=models.CASCADE)
    # From 6 to 10
    promedio = models.FloatField()
    boleta = models.FileField(
        upload_to='boleta/', validators=[validar_tamano_archivo])
    carrera = models.CharField(max_length=128)

    def __str__(self):
        """
        Returns a string representation of the application.

        Returns:
            str: A summary of the application.
        """
        return "{} - {} - {}".format(self.becario, self.fecha_solicitud, self.estado)


class SolicitudEspecial(Solicitud):
    """
    Represents a special scholarship application.

    Attributes:
        diagnostico_medico (str): The medical diagnosis for the special case.
        tipo_educacion (str): The type of education for the special case.
        certificado_medico (FileField): The medical certificate.
        certificado_escolar (FileField): The school certificate.
    """
    diagnostico_medico = models.CharField(max_length=128)
    tipo_educacion = models.CharField(max_length=128)
    certificado_medico = models.FileField(
        upload_to='certificado_medico/', validators=[validar_tamano_archivo])
    certificado_escolar = models.FileField(
        upload_to='certificado_escolar/', validators=[validar_tamano_archivo])

    def __str__(self):
        """
        Returns a string representation of the application.

        Returns:
            str: A summary of the application.
        """
        return "{} - {} - {}".format(self.becario, self.fecha_solicitud, self.estado)


class LoginAttempt(models.Model):
    """Failed sign-in counter, shared by all gunicorn workers.

    Keyed by the normalized username so failures for one account never block
    another. Rows expire after LOGIN_LOCKOUT_SECONDS.
    """

    key = models.CharField(max_length=255, primary_key=True)
    count = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField(db_index=True)

    def __str__(self):
        return "{} ({})".format(self.key, self.count)


def _file_fields(instance):
    return [field for field in instance._meta.fields
            if isinstance(field, models.FileField)]


@receiver(pre_save)
def remember_replaced_files(sender, instance, **kwargs):
    """Remembers the stored files so post_save can delete replaced ones."""
    instance._old_file_names = {}
    if not instance.pk:
        return
    field_names = [field.name for field in _file_fields(instance)]
    if not field_names:
        return
    old = sender.objects.filter(pk=instance.pk).values(*field_names).first()
    if old:
        instance._old_file_names = {
            name: value for name, value in old.items() if value}


@receiver(post_save)
def delete_replaced_files(sender, instance, **kwargs):
    """Deletes replaced files once the save transaction commits."""
    for field_name, old_name in getattr(
            instance, '_old_file_names', {}).items():
        field_file = getattr(instance, field_name)
        if field_file.name != old_name:
            storage = field_file.storage
            transaction.on_commit(
                lambda storage=storage, name=old_name: storage.delete(name))
    if hasattr(instance, '_old_file_names'):
        del instance._old_file_names


@receiver(post_delete)
def delete_files_on_delete(sender, instance, **kwargs):
    """Removes uploaded files once the delete transaction commits."""
    for field in _file_fields(instance):
        field_file = getattr(instance, field.name)
        if field_file:
            storage, name = field_file.storage, field_file.name
            transaction.on_commit(
                lambda storage=storage, name=name: storage.delete(name))
