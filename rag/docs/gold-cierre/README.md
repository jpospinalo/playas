# Vigencia y límites del Gold definitivo

Inventario técnico de normas y actos relacionados con el Gold. Corte del Gold: 21 de diciembre de 2026. La primera revisión del inventario es el 1 de febrero de 2027.

- [Inventario por fuente](INVENTARIO-VIGENCIA.json). Conserva el grado de verificación acreditado de cada entrada y los vencimientos del Decreto 614 (31 de enero de 2027) y del Decreto 532 (13 de abril de 2027).
- [Política técnica](POLITICA-VERIFICACION.json) y [resultado](VERIFICACION-VIGENCIA.json). El verificador lee el respaldo por archivo, con los IDs y metadatos del lote auditado.

Desde la raíz de corpus, el verificador de vigencia se reproduce con:

```sh
python3 -I -S -B rag/docs/gold-cierre/verificar_vigencia.py \
  data/chroma-releases/gold-a-f1f52a8d992d/GOLD_A.jsonl.gz \
  rag/docs/gold-cierre/POLITICA-VERIFICACION.json /tmp/atlas-vigencia.json
```

### Comprobación de las capas

Desde la raíz de la rama:

```sh
python3 -I -B rag/docs/gold-cierre/verificar_capas.py \
  data/chroma-releases/gold-a-f1f52a8d992d/GOLD_A.jsonl.gz \
  data/gold-catalogo.json data/PRUEBA-TRES-CAPAS.json data/documents
```

La comprobación valida cuerpos, metadatos, huellas, IDs y anclas. Silver y Bronze conservan los espacios que Gold corrigió. La comparación de anclas prescinde de ese espaciado.

El responsable propuesto es el responsable de producto de Atlas, con apoyo del equipo jurídico. La designación queda por confirmar.

## Límites conocidos

**Del contenido**

- **Cartagena:** el Decreto 2319 de 2025 se usa como vigente, pero no se conoce su fecha de publicación. Faltan el cuadro «Modelo de ocupación», las zonificaciones y las fichas de mobiliario.
- **Santa Marta:** el Gold no contiene los decretos 614 y 532. Atlas avisa que el horario cambió, pero no puede decir cuál es el temporal. Tampoco está comprobada la publicación del 614 en la gaceta.
- **65 fragmentos fuera de las respuestas** por vigencia sin verificar: 28 del Decreto 075 de 2013 (El Rodadero) y 37 del cuadro de Cartagena de 2015.
- **Vigencia no confirmada, en servicio:** Decreto 803 de 2004 y los artículos 4, 5 (numeral 14), 7, 49, 51 y 74 del Decreto Ley 2324 de 1984, estos con aviso.
- **REMAC 5:** le faltan los artículos que agregaron la Resolución 0247 de 2022 (agua de lastre) y la 0603 de 2022 (residuos de hidrocarburos), y los de proyectos de energía en el mar (5.3.10.19 y 5.3.10.20). Falta el Diario Oficial de la Resolución 0688 de 2020.
- **Planta de personal de DIMAR** (Decreto 5058 de 2009): tiene aviso, no el texto actual.
- **Sentencias:** faltan casi todas las notas al pie y parte de la numeración interna. Hay fragmentos muy cortos y 12 sin palabras clave ni resumen.
- **Cifras:** la lista de cifras restituidas es un mínimo. Alguna pudo escapar al cotejo.
- **Alcance de la revisión:** «sin cambios encontrados» no es una certificación jurídica. El corte es el 21 de diciembre de 2026.

**De la búsqueda o la respuesta** (proceso aparte)

- El acierto estricto en desarrollo sigue en 3 de 17 afirmaciones.
- 003 no recupera el artículo 65 del Decreto Ley 2106. 005 generaliza la licencia ambiental. 008 puede citar una norma local sin nombrar la ciudad. 011 no recupera los requisitos. 012 no recupera el artículo 128 de la Ley 1617.
- La pregunta directa sobre permisos en Cartagena recupera el artículo 18. Una versión coloquial no lo recuperó en nuestra simulación.
- T08 sigue abierto.

**De la operación**

- Las capas Bronze y Silver no sirven para volver a generar Gold. Se restaura desde el paquete.
- La fecha de corte es fija. **Ninguna norma vence sola:** alguien tiene que revisar el calendario.

## Fechas después del cierre

| Cuándo | Qué se hace | ¿Obliga a reabrir? |
|---|---|---|
| Cierre, 24 de diciembre de 2026 | La revisión conservada no identificó la derogatoria del Decreto 3888 ni un cambio que obligara a reabrir el Gold. Auditoría revisó después las ediciones 53.733 y 53.734 con el mismo resultado. Los actos 0640 a 0645 de Cartagena quedaron sin verificar y la consulta entre autorización y despliegue quedó sin acreditar. | Se mantuvo el Gold publicado |
| 1 de febrero de 2027 | Primera revisión. El Decreto 614 termina el 31 de enero | Solo si hay prórroga u horario nuevo. La nota lleva las dos fechas |
| 14 de abril de 2027 | El Decreto 532 termina el 13 de abril | Solo si hay prórroga u horario nuevo. La nota incluye las fechas aprobadas el 24 de diciembre |
| Cada trimestre | Revisar el inventario | Solo si cambió una norma del Gold |

## Qué obliga a reabrir

1. Cambia, se deroga o se prorroga una norma que Atlas usa como vigente.
2. Llega de Cartagena un documento que cambia una respuesta, como el cuadro nuevo o una fecha de publicación que afecte su vigencia.
3. Aparece un error que cambia una respuesta.
4. Una respuesta jurídica contradice un texto o un aviso del Gold.

Todo lo demás se acumula para la revisión trimestral. Cada modificación del contenido crea una nueva versión del contenido. Las mejoras de recuperación pueden crear otro índice sobre el mismo contenido. Ese índice requiere medición y autorización propias.

## Versiones de contenido e índice

- **Contenido** `0923a5b01d4c367e27dcaf01e9a2f4f131b245977e5c96412562816a5373f2d7`. Identificadores, cuerpos y metadatos en el orden del payload. Se reabre por las causas anteriores.
- **Índice** `838855545870c377b10a643a1e98129d49a2fd6542176bfedf15e80ee9a975d8`. Vectores Float32, entradas y parámetros de BM25, configuración de Chroma y fusión. Se deriva del contenido y puede tener otra versión sobre ese mismo contenido, con su propia medición y autorización.

El [manifiesto de versiones](../../../data/GOLD-VERSIONES.json) detalla el cálculo. Consulte la [ficha del corpus](FICHA-DEL-CORPUS.md).

## Otros límites de forma

- Persisten palabras cortadas en unos 39 fragmentos del REMAC 5, sobre todo en el índice y en el anexo 5.5.1.14, y en pocos pasajes de sentencias.
- Permanecen unas 17 sustituciones de letras por OCR y algunos símbolos de imagen o viñeta.
- Hay 64 fragmentos con el encabezado siguiente pegado al final y 41 que son solo encabezado.
- Los artículos 5.2.2.1.2.2 y 5.2.6.2.2.1 del REMAC están incluidos en el artículo anterior.
- Dieciocho resúmenes de conceptos dicen «El tribunal». El campo Radicado está vacío en Serpa 1990 y TAA 2015-281.
- Palencia puede describir lo citado sin advertir expresamente la derogación en el texto de la respuesta. La cita y el acordeón sí muestran la nota.
