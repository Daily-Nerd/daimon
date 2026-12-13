---
sidebar_position: 1
description: "Todos los comandos de daimon agrupados por tarea, con flags y valores por defecto generados desde la CLI, más las reglas que valen para todos."
---

# Referencia CLI

Cada comando de daimon, agrupado por lo que querés hacer. Cada página de grupo se genera a partir de los parsers de argumentos de la CLI, así que un flag o un valor por defecto se describe en un solo lugar: el código. `daimon <comando> --help` imprime los mismos datos.

| grupo | comandos |
| --- | --- |
| [Preparar](setup.md) | `configure`, `hooks`, `skill`, `check`, `heal`, `import`, `mcp` |
| [Brief](brief.md) | `brief`, `recall`, `handoff` |
| [Comprobar](check.md) | `why`, `diff`, `blame`, `verify-receipt`, `audit`, `audit-quotes`, `serve`, `relations` |
| [Corregir](correct.md) | `resolve`, `reverify`, `trust`, `anchor`, `refute`, `ruling`, `amend` |
| [Olvidar](forget.md) | `forget`, `unforget` |
| [Coordinar](coordinate.md) | `request`, `decide` |
| [Estado](status.md) | `status`, `stats`, `log`, `loops`, `projects`, `slug`, `bucket`, `ledger`, `team` |
| [Internos](internals.md) | `serialize`, `write-checkpoint`, `recall-inject`, `action-recall`, `request-inject` |

En un home con alcance de inquilino (`DAIMON_TENANT_SCOPED`) ningún verbo deja
que quien llama salga de su propio proyecto: `--slug`, `--all-projects`,
`audit privacy --all`, `brief --global-fallback` y un `--project` que nombre
otro bucket se rechazan con un error claro, y `decide` no muestra cuentas de
otros proyectos. Sin alcance de inquilino los verbos se comportan como se
describe en las [notas de comandos](notes.md). Una shell todavía puede cambiar su propio directorio o entorno,
así que la CLI no es un límite contra un agente que tenga una; las
herramientas MCP y la biblioteca sí lo son.

## Estabilidad

daimon es pre-1.0. Una versión que rompe un comando, un flag o una salida contra la que scripteás llega como un salto de versión menor, así que el número de versión solo no te avisa. Cada cambio así aparece bajo `### ⚠ BREAKING CHANGES` en `CHANGELOG.md`, con prosa que dice qué se movió y qué hacer. Fijá una versión exacta y leé esa sección antes de cambiar. Para las llamadas de biblioteca con las que puede contar un proceso anfitrión, mirá la [API de Python](../python-api.md).

## Códigos de salida de los auditores

Los auditores comparten un mismo contrato de salida, para que un script pueda
actuar sobre la respuesta:

| salida | significado |
| --- | --- |
| `0` | limpio comprobado, se escaneó cada superficie y no se encontró nada |
| `1` | hay residuo; el reporte nombra la superficie y el hash (nunca el texto) |
| `3` | no se puede probar, alguna superficie no se pudo leer, o no había nada en alcance para escanear. Nunca lo trates como limpio |

`--project <dir>` acota a un proyecto, `--all` audita cada proyecto local
(cada uno contra sus propias lápidas); los dos son mutuamente excluyentes.

## Un store que no se puede escribir

Un comando que escribe en el store y lo encuentra sin permiso de escritura (un permiso, un montaje de solo lectura, un sandbox que niega la escritura) imprime una línea y sale con `5`, sin traceback:

```
error: storage not writable: /path/to/checkpoints (errno 1: Operation not permitted)
```

La línea nombra la ruta que el sistema de archivos rechazó y el errno, así que son permisos del host para cambiar, no un proyecto para registrar. Los otros motivos por los que una escritura no queda conservan su propio mensaje: `daimon is disabled (DAIMON_DISABLE is set)` y `project unknown`. `daimon status` muestra `store writable: yes` o `store writable: no (<ruta>, errno N)`, a partir de una prueba que no deja ningún archivo. Los otros códigos en uso son `0` (hecho), `1` (rechazado o nada para hacer), `2` (uso, o una lectura rechazada), `3` (los auditores, arriba), `4` (un forget que no puede terminar) y `75` (ya hay un serialize corriendo para la sesión).

## Un checkout rechazado

Con la postura git sellada, un proyecto cuyo checkout se rechaza nunca se responde como un proyecto vacío. Todo comando que lee los datos de un proyecto sale con `2` y dice el motivo en stderr. Un directorio que no es un checkout (`no-git-below-ceiling`, `not-a-dir`) no se rechaza: lee su propio bucket, nombrado por su ruta literal. Un directorio fuera del techo sí se rechaza, porque daimon no miró ahí:

```
error: project refused (config-key:core.pager): /path/to/project
```

Con `--json`, stdout lleva un solo objeto en lugar de la salida habitual, así que mirá primero el código de salida:

```json
{"refused": {"code": "config-key:core.pager",
             "config": {"section": "core", "name": "pager", "subsection": null},
             "path": "/path/to/project"}}
```

`config` es `null` cuando el código no es uno `config-key:`. `subsection` se completa solo para `lfs` bajo `filter` y es `null` en los demás casos. Un proyecto sin reglas sigue saliendo con `0` y `[]`.

`brief`, `status`, `projects`, `stats`, `hooks install`, `hooks status` y los comandos de hooks (`serialize`, `heal`, `recall-inject`, `request-inject`, `action-recall`) no rechazan: el briefing y el status dicen el rechazo en el propio texto, y un hook nunca bloquea al host. Las herramientas MCP siguen la misma división: `recall` y `requests_inbox` devuelven un error de herramienta con el código, `brief` y `status` responden.

## Notas de comportamiento

Las páginas generadas dicen qué es cada flag. Lo que hace un comando más allá de eso (rechazos, códigos de salida, qué escribe, cómo se comportan los paneles) está en las [notas de comandos](notes.md) y en las guías y páginas de concepto enlazadas desde cada grupo.
