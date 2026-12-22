"""Una marca de origen de un caso, guardada como traza y sin columna en ``Formulario``.

La usan ``marca_de_oficio`` y ``marca_importacion``. Se escribe al **crear** el caso. No
depende de otros servicios, para que cualquiera la importe sin ciclos.
"""

from dataclasses import dataclass

from django.db.models import Exists, OuterRef

from programas.models import TracaFormulario


@dataclass(frozen=True)
class MarcaDeCaso:
    campo: str
    detalle: str

    def tiene(self, formulario_pk):
        """Consulta puntual por el índice de ``formulario_id``."""
        return TracaFormulario.objects.filter(formulario_id=formulario_pk, campo=self.campo).exists()

    def marcada(self):
        """``Exists`` correlacionado por ``formulario_id`` (indexado), para filtrar o excluir en
        un queryset de ``Formulario``: nunca un ``IN`` con ids."""
        return Exists(TracaFormulario.objects.filter(formulario_id=OuterRef("pk"), campo=self.campo))

    def marcar(self, formulario, usuario):
        """Escribe la marca si el caso no la tiene. Idempotente."""
        if self.tiene(formulario.pk):
            return False
        from programas.services.becas import registrar_traza

        registrar_traza(formulario, usuario, [(self.campo, "", self.detalle)])
        return True
