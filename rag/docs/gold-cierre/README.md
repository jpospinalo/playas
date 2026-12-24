# Vigencia y límites del Gold definitivo

Inventario técnico de las 29 fuentes declaradas en curation, con 14 filas suplementarias para el seguimiento de actos y relaciones. Corte del Gold: 21 de diciembre de 2026. La primera revisión del inventario es el 1 de febrero de 2027.

- [Inventario por fuente](INVENTARIO-VIGENCIA.json). Conserva el grado de verificación acreditado de cada entrada y los vencimientos del Decreto 614 (31 de enero de 2027) y del Decreto 532 (13 de abril de 2027).
- [Política técnica](POLITICA-VERIFICACION.json) y [resultado](VERIFICACION-VIGENCIA.json). El verificador lee el respaldo por archivo, con los IDs y metadatos del lote auditado.

Desde la raíz de corpus, el verificador de vigencia se reproduce con:

```sh
python3 -I -S -B rag/docs/gold-cierre/verificar_vigencia.py \
  data/chroma-releases/gold-a-b83389e19163/GOLD_A.jsonl.gz \
  rag/docs/gold-cierre/POLITICA-VERIFICACION.json /tmp/atlas-vigencia.json
```

## Límites observados

| Caso | Alcance del límite |
| --- | --- |
| 003 | El art. 65 del DL 2106 de 2019 está en el Gold y quedó fuera del contexto de la pregunta sobre el muelle. |
| 005 | La respuesta generaliza la exigencia de licencia ambiental a partir de pasajes de alcance más amplio que la instalación desmontable consultada. |
| 008 | El modelo puede citar una norma local sin nombrar su jurisdicción. En la segunda respuesta de activación omitió decir que el Decreto 1811 de 2015 citado es de Cartagena. |
| 011 | La respuesta no precisa el trámite de Playa Blanca e incluye una referencia a la Capitanía de Santa Marta. |
| 012 | El art. 128 de la Ley 1617 está incorporado y quedó fuera del contexto. La respuesta dejó abierta la autorización aplicable a la boda. |
| DL 2324, arts. 3 y 166 a 180 | Las dos copias bajo el mismo nombre llevan la consulta de selección directa a la búsqueda híbrida. En el control del art. 166 el respaldo pasó del primer al segundo puesto. |
| T05 | Una respuesta omitió reconocer la sustitución del art. 171 aunque citó el art. 66 del DL 2106 y describió su regla de publicidad. |
| T08 | La generación puede aceptar el supuesto de que la publicidad del trámite antecede a la solicitud. Registrar ese defecto por separado del respaldo del art. 66. |
| Consultas fechadas | Una fecha reconocida por el filtro no garantiza que llegue la versión esperada. Entre los controles quedaron sin ese pasaje «¿Qué decía el artículo 5.3.1.10 en el año 2022?» y el seguimiento «¿Y en 2022?». |
| Decreto 614 de 2026 | Sigue pendiente la fecha de publicación en la gaceta y, por tanto, la fecha de efecto. El inventario conserva el vencimiento declarado. |

El Decreto 2319 de 2025 de Cartagena queda pendiente de ejemplar firmado y publicación en la Gaceta Distrital. El paquete se conserva conforme al corte auditado.

La [guía de despliegue](../DESPLIEGUE.md) conserva la r5 como punto de vuelta y describe cómo verificarla.
