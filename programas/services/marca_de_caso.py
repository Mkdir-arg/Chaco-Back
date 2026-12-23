"""Una marca de origen de un caso, guardada como traza y sin columna en ``Formulario``.

La usan ``marca_de_oficio`` y ``marca_importacion``. Se escribe al **crear** el caso. No
depende de otros servicios, para que cualquiera la importe sin ciclos.
"""

from dataclasses import dataclass

from django.db.models import Exists, OuterRef

from programas.models import TracaFormulario

#: Cuántas trazas trae el detalle del caso.
TRAZAS_EN_PANTALLA = 50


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

    def traza(self, formulario, trazas):
        """La traza de la marca, con quién y cuándo, o ``None``.

        ``trazas`` son las que la pantalla ya trajo. La marca es de las más viejas: solo se
        consulta aparte si no está ahí y el caso tiene más trazas que las traídas."""
        encontrada = next((traza for traza in trazas if traza.campo == self.campo), None)
        if encontrada is None and len(trazas) >= TRAZAS_EN_PANTALLA:
            encontrada = formulario.trazas.select_related("editado_por").filter(campo=self.campo).first()
        return encontrada

    def marcar(self, formulario, usuario):
        """Escribe la marca si el caso no la tiene. Idempotente."""
        if self.tiene(formulario.pk):
            return False
        from programas.services.becas import registrar_traza

        registrar_traza(formulario, usuario, [(self.campo, "", self.detalle)])
        return True
