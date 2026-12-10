---
description: "Que hosts soporta daimon y hasta donde llega cada uno: captura e inyeccion de briefings en Claude Code, Codex, Kimi Code, Gemini CLI y Windsurf."
---

# Guías de configuración por host

Daimon cierra un ciclo de captura -> inyección alrededor del host de agentes
que uses: un hook de fin de sesión escribe un checkpoint, y un hook de inicio
de sesión (o por prompt) convierte el último checkpoint en un briefing. La
profundidad del soporte varía según los eventos de hook que cada host expone.

| Host | Instalación | Captura | Inyección del briefing | Importación | Estado |
|---|---|---|---|---|---|
| [Claude Code](./claude-code.md) | Plugin (`/plugin install daimon@daimon`) o manual `hook/daimon-hooks.py install` | El hook `SessionEnd` lanza `daimon serialize` en segundo plano | El hook `SessionStart` inyecta el briefing; el hook `UserPromptSubmit` agrega recall proactivo (solo plugin) | automática: `~/.claude/projects/<slug>/*.jsonl`, por el cwd registrado | validado en uso real a diario |
| [Codex](./codex.md) | `daimon hooks install codex` | El hook `SessionEnd` serializa al cierre ordenado; el hook `Stop` con throttle cubre el resto | El hook `SessionStart` inyecta vía `additionalContext` | automática: `$CODEX_HOME/sessions` y `archived_sessions`, por el cwd de `session_meta` | captura validada en uso real (desde 2026-08-06) |
| [Gemini CLI](./gemini.md) | Manual `hook/gemini-hooks.py install` (desde un clon) | El hook `SessionEnd` lanza `daimon serialize` cuando `transcript_path` no está vacío (gemini-cli v0.21.0 o posterior; el stub de `gemini-cli#14715` está corregido ahí) | El hook `SessionStart` inyecta vía `additionalContext` | no soportada (sin raíz registrada) | captura no verificada: ninguna sesión real de Gemini pasó por serialize desde la corrección upstream |
| [Windsurf (Cascade)](./windsurf.md) | `daimon hooks install windsurf` | Serialización con throttle en `pre_user_prompt` / `post_cascade_response(_with_transcript)` | Ninguna: Cascade no tiene evento equivalente a inicio de sesión; la skill instruye al agente a ejecutar `daimon brief --team` en la terminal al empezar | por ruta (no registra proyecto, pasa `--transcript`) | validado en uso real |
| [Kimi Code](./kimi.md) | `daimon hooks install kimi` | El hook `SessionEnd` serializa al cerrar la sesión interactiva; el hook `Stop` con throttle es la única vía en modo print | El hook `UserPromptSubmit` inyecta con tu primer prompt (sin canal de inicio de sesión) | por ruta (no registra proyecto, pasa `--transcript`) | medido en una sola sesión en vivo (2026-09-09) |
| [Antigravity](./antigravity.md) | `daimon hooks install antigravity` | El hook `Stop` con throttle lanza `daimon serialize` en segundo plano (omitiendo logs de subagentes); el barrido de `SessionStart` cubre los turnos finales regulados | El hook `SessionStart` inyecta vía `injectSteps` (`systemMessage`) | por ruta (no registra proyecto, pasa `--transcript`) | validado en uso real en Antigravity CLI 1.5.27 (2026-12-09) |

La columna Importación es lo que `daimon import` hace con las sesiones pasadas
de un host, el primer llenado acotado de
[Importar sesiones pasadas](../guides/import-past-sessions.md).
Un host marcado «automática» se descubre solo con `--project`. Uno marcado
«por ruta» entra por `--transcript`, porque nada en su archivo nombra el
proyecto. Uno marcado «no soportada» no tiene una raíz de transcripciones que
daimon registre, así que la importación no llega por ninguna vía; Hermes, que
no tiene página acá, está de ese lado junto con Gemini CLI.

## Backend de serialización por host

Un host que corre su propia CLI de modelo puede hacer que la llamada de
serialización use esa CLI nombrando un backend en `DAIMON_LLM_BACKEND`. No todos
los hosts tienen uno.

| Host | Backend nombrado | Notas |
|---|---|---|
| Claude Code | `claude-cli` | Preset sin configuración. |
| Codex | `codex-cli` | Informa una credencial rechazada como causa propia; ver [Codex](./codex.md#serializar-en-la-cli-de-codex). |
| Kimi Code | ninguno | No soportado. Usá `DAIMON_LLM_COMMAND` con la CLI que prefieras. |
| Gemini CLI | ninguno | No soportado. Usá `DAIMON_LLM_COMMAND`. |
| Antigravity | ninguno | No soportado. Usá `DAIMON_LLM_COMMAND` (o `claude-cli` / `codex-cli` / `litellm`). |
| Windsurf (Cascade) | ninguno | No soportado. Usá `DAIMON_LLM_COMMAND`. |

## Quién escribió un mensaje

Una fila con rol de usuario en un transcript es solo una posición. Los hosts
también escriben cuerpos de skills, salida de hooks, avisos de tareas y
mensajes de otras sesiones en filas de usuario, así que el cargador registra
una sola vez quién produjo cada mensaje admitido, como `authored_by`:
`person`, `host` o `unknown`. La atribución de citas, `daimon stats` (la línea
de roles de citas cuenta "solo usuario" únicamente para palabras de una
persona), las etiquetas de enmiendas, el hablante de la sesión y el límite de
contexto de herramientas leen ese campo y nunca el rol. Cuando un host no da
señal el valor es `unknown`, que nunca se trata como una persona.

| Host | Un mensaje de una persona es | Sin señal |
|---|---|---|
| Claude Code | `origin.kind` human con un `promptSource` typed, queued o suggestion_accepted | `unknown` (filas de comandos slash y de shell, mensajes de otras sesiones) |
| Kimi Code | `origin.kind` user | `unknown` |
| Codex | un mensaje de usuario que lleva `client_id` | `unknown` (una correlación, no un contrato documentado) |
| Windsurf (Cascade) | la línea `user_input` | no aplica |
| Antigravity | un paso `USER_INPUT` con `source` igual a `USER_EXPLICIT` | `unknown` (los pasos `SYSTEM` y `MODEL` se registran como `host`) |
| Hermes | sin señal | `unknown` |
| Gemini CLI, Cursor | no soportado: no hay adaptador de transcript | no aplica |

Los blobs de petición (filas `api-request-blob`, que reproducen una petición
completa al modelo) nunca se leen como mensajes, sea cual sea el rol que
lleven.

## Qué lleva todo briefing

Por la vía que llegue, un briefing lleva lo mismo alrededor del cuerpo: el
batón, las reglas vigentes, el conteo de decisiones, los cuatro paneles de
pedidos (pedidos que esperan tu respuesta, decisiones sobre pedidos que
enviaste, pedidos que debes, pedidos que nadie mueve), una advertencia de
formato de versión y el pie de lo retenido. Lo escribe un único compositor,
así que los bytes coinciden; mira
[Formato del briefing](../reference/briefing-format.md).

| Vía | Hosts | Pedidos y paneles |
|---|---|---|
| `daimon brief` ejecutado por un hook | Claude Code, Codex, Gemini CLI, Antigravity (inicio de sesión), Kimi Code (primer prompt) | Soportado. La deriva de anclas y `--team` también son extras solo de la CLI. |
| MCP `daimon_brief` | Windsurf (sin hook de briefing, el agente llama la herramienta) y cualquier otro host MCP | Soportado. Se marca como visto cuando la respuesta ya se escribió. |
| Hook en proceso de Hermes | Hermes | Soportado. |
| API de Python `render_briefing` | Hosts que embeben daimon | Soportado. Se marca como visto al volver; `preview_briefing` no marca nada. |

Los paneles pertenecen al briefing del propio proyecto. Una lectura de otro
proyecto (un slug, `daimon brief --project` que nombra otro proyecto, o una
ruta bajo el permiso entre proyectos) no muestra
ninguno y no marca nada como visto para ese proyecto.

## Tres piezas móviles

Cada configuración de host combina hasta tres piezas, instaladas de forma
independiente:

- **Los hooks** capturan tus sesiones y (donde el host lo permite) inyectan el
  briefing como contexto. Claude Code tiene un plugin empaquetado; los demás
  hosts instalan scripts de hook independientes vía
  `daimon hooks install <host>` (Windsurf, Codex, Kimi Code) o los scripts
  manuales de ciclo de vida bajo `hook/` (Gemini, y Claude Code sin el
  plugin).
- **La skill** (`daimon skill install <host>`) le enseña al agente del otro
  lado del hook cómo usar lo que los hooks capturan — leer el briefing al
  inicio de sesión (obteniéndolo con `daimon brief --team` cuando el host no
  inyecta nada, p. ej. Windsurf), tratar los ítems `verbatim` como citas
  inmutables, verificar afirmaciones que parezcan desactualizadas antes de
  repetirlas.
- **El CLI `daimon`** es la única fuente de verdad a la que todos los hooks
  delegan la serialización, el renderizado y el almacenamiento — instálalo una
  vez (`uv tool install 'daimon-briefing[pretty]'`) y los hooks de todos los
  hosts comparten el mismo almacén de checkpoints.

Elige tu host arriba para la guía completa. Un runtime que no figura igual puede
alimentar a daimon: mira [Cualquier otro runtime](./any-runtime.md).
