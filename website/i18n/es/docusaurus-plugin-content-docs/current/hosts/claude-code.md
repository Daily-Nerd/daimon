---
description: "Configura daimon en Claude Code con el plugin o con hooks manuales: el loop completo de captura e inyeccion, validado en uso diario, con recall proactivo."
---

# Claude Code

Claude Code es el host con soporte más profundo: el ciclo completo
(serialize -> carry -> brief -> recall) corre en él en uso real a diario, y
los incidentes de campo retroalimentan el código — el rastro de evidencia
vive en el
[logbook de investigación](https://github.com/Daily-Nerd/daimon/blob/main/research/README.md).

## Instalación (plugin — recomendado)

```
/plugin marketplace add Daily-Nerd/daimon
/plugin install daimon@daimon
```

El plugin registra por sí mismo los hooks `SessionStart` / `UserPromptSubmit`
/ `SessionEnd` / `PreToolUse` vía `.claude-plugin/plugin.json` + `hooks/hooks.json`. El orden
no importa respecto a instalar el CLI `daimon`: si los hooks llegan antes que
el CLI, las sesiones arrancan con normalidad y el hook imprime una línea con
la sugerencia de instalación en lugar de un briefing.

> **No mezcles rutas de instalación.** Quien usa el plugin **no** debe correr
> además el instalador manual de abajo — ambas rutas coexistiendo registran
> los hooks dos veces (briefings dobles, llamadas LLM de serialización
> dobles). Para pasar de manual a plugin: ejecuta primero
> `python3 hook/daimon-hooks.py uninstall`.

## Instalación (manual, desde un clon)

Trabajando desde un checkout del código sin el sistema de plugins,
`hook/daimon-hooks.py` es el gestor de ciclo de vida:

```sh
python3 hook/daimon-hooks.py install   [--dry-run]
python3 hook/daimon-hooks.py uninstall [--dry-run]
python3 hook/daimon-hooks.py status
```

Install copia los scripts de hook a `~/.claude/hooks/` y los registra bajo
`SessionStart` / `SessionEnd` / `PreToolUse` en `~/.claude/settings.json` (idempotente; los
settings se respaldan antes de cada mutación). El recall proactivo (el hook
`UserPromptSubmit` de más abajo) viene solo con el plugin; la instalación
manual registra únicamente estos tres eventos. Requiere el CLI `daimon` en el
PATH — `uv tool install 'daimon-briefing[pretty]'`, mira el
[inicio rápido](../getting-started/quickstart) — y los hooks también aceptan
el alias obsoleto `daimon-briefing` como respaldo. Después de actualizar el
CLI, re-ejecuta install para que los scripts de hook queden sincronizados.

## Qué hace cada script

Cuatro scripts corren en este anfitrión, sea cual sea la ruta de instalación
que los registre. Tres cierran el ciclo de captura -> inyección; el cuarto
custodia las acciones de shell:

- **`daimon-session-brief.py`** — hook `SessionStart`. Lee el payload de stdin
  y delega en el CLI `daimon brief` instalado (única fuente de verdad para el
  renderizado); imprime el briefing a stdout, que Claude Code inyecta como
  contexto de sesión. **Enrutamiento por proyecto:** el hook no elige un
  checkpoint. El `cwd` del payload se reenvía al CLI vía `DAIMON_PROJECT_DIR`,
  y `daimon brief --label` lee el checkpoint de este proyecto (regla de slug
  del bucket: `/Users/x/proj` -> `-Users-x-proj`; corré
  [`daimon slug <path>`](../reference/cli/status.md) para imprimirlo para
  cualquier ruta; no es el esquema que usa Claude Code para
  `~/.claude/projects`, que pliega `_` donde daimon lo conserva) e imprime la
  línea `DAIMON BRIEFING (checkpoint: ..., written ... ago)` sobre el
  briefing; el hook la imprime tal cual. Un proyecto sin checkpoint propio no
  recibe el briefing de otro proyecto. El checkpoint global se lee solo cuando
  `DAIMON_BRIEF_GLOBAL_FALLBACK` lo habilita, para un proyecto con identidad, y
  nunca en un home con `DAIMON_TENANT_SCOPED`; la etiqueta termina entonces en
  `(global fallback - checkpoint may be from another project)`. Un payload sin
  `cwd` cae al directorio de trabajo del propio proceso del hook, nunca al
  puntero global, y un proyecto sin identidad no recibe briefing. Un `daimon`
  anterior a `--label` imprime el briefing sin la línea de etiqueta. Lo mismo
  vale para los hooks de Codex, Gemini y Kimi. Fail-open: siempre sale con 0, imprime una línea de
  diagnóstico ante una falla en lugar de morir en silencio. Respeta
  `DAIMON_DISABLE` y `DAIMON_CHECKPOINT_DIR`.
- **`daimon-session-end.py`** — hook `SessionEnd`. Lee el payload de stdin y
  lanza `daimon serialize <transcript_path>` como proceso desacoplado en
  segundo plano — la serialización es una llamada LLM (30s+ en sesiones
  largas) y nunca debe bloquear `/exit`. El `cwd` del payload se pasa al hijo
  como `DAIMON_PROJECT_DIR`, así el serializador escribe el
  `<slug>/latest.json` de este proyecto además del `latest.json` global
  (conservado por compatibilidad y para la ruta de fallback). Sin `cwd` ->
  entorno del hijo intacto, solo-global como antes. Los diagnósticos y la
  salida del serializador aterrizan en `~/.daimon/logs/serialize.log` — tanto
  la línea de éxito `wrote checkpoint: <path> (took Ns)` como las líneas de
  error con nombre (`... after Ns`) llevan los segundos transcurridos.
  Fail-open, respeta `DAIMON_DISABLE`. No se dispara en kills duros (terminal
  cerrada, SIGKILL) — los briefings aún pueden quedar desactualizados, y por
  eso el encabezado de `SessionStart` muestra la edad del checkpoint.

  Las credenciales del LLM vienen de `~/.daimon/env` (mira
  [Conecta un LLM](../getting-started/quickstart#2-conecta-un-llm)) — los
  hooks heredan el entorno del proceso host, no tu perfil de shell, así que
  `DAIMON_LLM_API_KEY` / `DAIMON_LLM_MODEL` / `DAIMON_LLM_BASE_URL` van en
  ese archivo (chmod 600). Sin él, la serialización falla rápido con un error
  con nombre en `~/.daimon/logs/serialize.log`.
- **`daimon-prompt-recall.py`** — hook `UserPromptSubmit` (recall proactivo:
  "trabajaste en esto antes"). Se dispara en cada prompt, envía el prompt a
  `daimon recall-inject` por stdin, e inyecta un puntero de una línea cuando
  el prompt se solapa con un pendiente previo. Como se dispara por prompt,
  las fallas son silenciosas (exit 0, sin salida) — lo único que imprime es
  una sugerencia real. Los prompts que no son una persona pidiendo trabajo
  nunca coinciden: los comandos slash (directivas del host) y los bloques
  emitidos por el host — notificaciones de tareas en segundo plano, mensajes
  de agentes o compañeros de equipo, salida de comandos.
  La instalación como plugin también declara el [servidor MCP de solo
  lectura](../reference/mcp) en `mcpServers`, así que este puntero nombra la
  herramienta `daimon_recall` en lugar del comando de shell
  `daimon recall "..."` — el propio hook del plugin fija
  `DAIMON_MCP_TOOL_AVAILABLE=1` porque es la única vía de instalación que
  garantiza también registrar esa herramienta. La instalación manual de
  abajo no fija este flag y mantiene la forma de comando de shell salvo que
  registres el servidor MCP vos mismo.

- **`daimon-pre-action.py`** — hook `PreToolUse`, matcher `Bash`. **Este es el
  primer hook de daimon que puede hacer fallar una acción del anfitrión.**
  Antes de que corra un comando de shell, lee el manifiesto de checks armados,
  se queda con los armados para el directorio de trabajo de la acción y corre
  aquellos cuyo patrón coincide con el comando. Un check ratificado con
  intención `enforce` que reporta una violación, o un sujeto que daimon no
  pudo leer, vuelve como el rechazo estructurado de Claude Code y el comando
  no corre; `warn` vuelve como un permiso que lleva la razón; `record-only` no
  le dice nada al anfitrión. Todo lo que decide vive en `checks_host.py`, que
  se carga desde al lado del script, y el script solo nombra a su anfitrión.
  Sale con 0 en todos los caminos, no escribe nada en stderr y escribe o bien
  un objeto JSON o bien nada. Mira
  [Checks en ejecución](../reference/check-runtime.md).

  Cada corrida agrega una fila a `~/.daimon/logs/checks.jsonl`. Una fila
  prueba que el check CORRIÓ. Solo `decision_emitted: deny` bajo `enforce`
  cierra la distancia entre un check que corrió y un check que fue respetado.
  El archivo tiene un tope de 256 KiB y conserva los últimos 64 KiB, así que
  los conteos que daimon reporta desde ahí cubren una ventana y cada
  superficie que los imprime dice dónde arranca esa ventana.

  `DAIMON_DISABLE=1` en el entorno del anfitrión apaga todos los hooks de
  daimon, este incluido, y es la salida de un check `enforce` cuyo patrón
  coincide con más de lo que querías: el comando que retira la regla es a su
  vez una acción de shell que el check rechazaría.

  El presupuesto es compartido por toda la acción, no se le da a cada check,
  así que en un manifiesto cargado un check tardío puede encontrar el tiempo
  ya gastado y reportar `unresolved`, que rechaza bajo `enforce` y advierte
  bajo `warn`. Mantené pocos checks armados por proyecto y sus cuerpos
  rápidos.

Estos dos scripts de captura/inyección se cablean de una de dos maneras
mutuamente excluyentes — elige UNA (ambas a la vez disparan todo dos veces
por sesión: dos inyecciones de briefing, dos llamadas LLM de serialización).
Mira las secciones de instalación de arriba.

## Filas que una captura nunca lee

Una captura lee la conversación y nada de lo que el anfitrión o un hook
escribió alrededor. Estas reglas deciden qué filas de la transcripción se
excluyen, cada una con un código estable:

| Código | Fila descartada |
|---|---|
| `sidechain` | `isSidechain` es verdadero (un intercambio de sub-agente) |
| `meta` | `isMeta` es verdadero |
| `attachment` | el `type` de nivel superior es `attachment`, sea cual sea su tipo interno |
| `compact-summary` | `isCompactSummary` es verdadero |
| `session-owner`, `file-history-snapshot`, `file-history-delta`, `last-prompt`, `ai-title`, `mode`, `permission-mode`, `queue-operation`, `system`, `summary`, `pr-link`, `bridge-session`, `cost-state`, `tools-used`, `atis-latch`, `api-request`, `api-request-blob`, `api-request-shape` | registro interno del anfitrión: el `type` de nivel superior es este nombre y la fila no nombra ningún rol. El código es el tipo |

La salida de un hook llega a la transcripción como filas de tipo attachment,
el briefing de daimon incluido, así que nada de eso se vuelve a leer. Una fila
attachment se descarta aunque también lleve un `message`. El contrato que un
anfitrión puede fijar: una fila leída por el cargador genérico con `type:
attachment` de nivel superior, o con `isSidechain`, `isMeta` o
`isCompactSummary` en verdadero, no aporta texto, ni id, ni fila de cobertura
a ninguna captura.

Un resumen de compactación es texto que escribió el modelo, así que la captura
conserva la conversación a partir de la cual se hizo el resumen, que casi
siempre está antes en el mismo archivo. Cuando un resumen es la primera fila de
conversación del archivo, la captura arranca sin ese contexto. Entonces
`serialize.log` recibe una línea, `note for <sesión>:
compact-summary-only-context`, y `admitted_messages` lleva la misma nota.

Cada línea no vacía de una transcripción termina en exactamente un grupo:
admitida, excluida (un código de arriba) o descartada con uno de estos
códigos:

| Código | Fila descartada |
|---|---|
| `no-role` | la fila no trae un turno que el adaptador lea: sin rol user o assistant, o un tipo de evento que no conoce |
| `unknown-row-type` | la fila declara un tipo de nivel superior que el adaptador no lee como turno, sea cual sea el rol que traiga |
| `no-content` | un turno sin texto |
| `tool-result-without-id` | un resultado de herramienta sin id del anfitrión con el cual citarlo |
| `tool-use-only` | una fila que solo contiene llamadas a herramientas sin un nombre válido |
| `tool-origin-unknown` | no se pudo identificar la invocación de la herramienta o el resultado pertenece a una invocación así |
| `unparsable-line` | una línea no vacía que no es un objeto JSON |

Cuando una captura descartó filas, `serialize.log` recibe una línea por motivo,
`note for <sesión>: rows-dropped: <motivo>=<n>`, y `admitted_messages` lleva
las mismas notas. Una transcripción con filas y sin conversación admitida es
una falla de lectura, no una sesión corta: `daimon serialize` y el hook de fin
de sesión escriben una línea `error: unreadable-transcript: ...`, que `daimon
status` cuenta y `daimon heal` reintenta. Un archivo sin ninguna fila es un
salto, `empty-transcript`, y también lo es un archivo donde todas las filas
fueron excluidas y ninguna descartada (una sesión que se abrió y se dejó solo
tiene filas internas): `no-conversation`. Una sola fila de forma desconocida
entre ellas basta para que vuelva a ser una falla. Una sesión que simplemente es corta sigue siendo el
salto `transcript too short`.

Un anfitrión puede atar sus propios tests a esto:

```python
from daimon_briefing import api

admitted = api.admitted_messages("session.jsonl")
admitted.messages   # tupla de mapeos de solo lectura: lo que lee una captura
admitted.notes      # códigos, o "código: detalle"; nunca lanza
api.EXCLUDED_ROWS   # código -> significado en una línea
```

Quitar un código es un cambio incompatible. Atá los códigos por inclusión, no
por igualdad, porque se puede agregar uno.

## Importar sesiones pasadas

`daimon import --project <dir>` descubre por sí solo las sesiones de este
host: lista `~/.claude/projects/<slug>/*.jsonl` y compara cada archivo por el
directorio de trabajo que registraron sus filas, nunca por el nombre del
directorio, que es un slug con pérdida. El plan, el tope y la reanudación
están en
[Importar sesiones pasadas](../guides/import-past-sessions.md);
cada rechazo está en las [notas de comandos](../reference/cli/notes.md).

## Modo host para el preset de la CLI de Claude

Un host que ejecuta daimon como proceso hijo puede fijar el preset `claude-cli`
igual que fija Codex, solo con el entorno del proceso (nunca `~/.daimon/env`):
`DAIMON_LLM_HOST=1`, `DAIMON_LLM_BACKEND=claude-cli`, `DAIMON_LLM_HOST_PROGRAM`
(ruta absoluta de un archivo real llamado `claude`, no un enlace simbólico y sin
escritura para otros) y `DAIMON_LLM_HOST_MODEL` (que se pasa con `--model`);
`DAIMON_LLM_HOST_PROGRAM_SHA256` es opcional. La llamada es
`<programa> -p --model <modelo> --output-format json --strict-mcp-config`, con
`--tools=`, `--setting-sources=` y `--no-session-persistence` añadidos cuando
`claude --help` los lista. En modo host las dos primeras son obligatorias: un
`claude` que no las lista se rechaza con `isolation-unavailable`, no se ejecuta
sin ellas. No se admite un directorio de configuración (esas dos opciones no
dejan configuración que leer), así que declarar `DAIMON_LLM_HOST_CONFIG_HOME` se
rechaza con `config-unsupported`. El login sigue llegando por el descriptor de
credencial, así que el campo `credential` del plan dice `descriptor`.

Todo lo demás coincide con el [modo host de Codex](./codex.md#modo-host): un
`DAIMON_LLM_COMMAND` o comando de rescate explícito se ignora con una sola línea
de aviso, nunca se busca en el `PATH`, una declaración incompleta o errónea se
rechaza con un motivo cerrado y la causa `host-preset`, y `api.host_preset()`
devuelve el plan antes de que arranque el hijo.

## Enséñale el protocolo al agente

```sh
daimon skill install claude      # ~/.claude/skills/daimon/SKILL.md
```

Install entrega dos skills: `daimon` (el protocolo) y `daimon-end`, el flujo de checkpoint en sesión `/daimon-end`, escrita al lado como `~/.claude/skills/daimon-end/SKILL.md`.

`daimon skill show` imprime el contenido de la skill; `daimon skill list`
muestra qué alcances soporta cada host. Re-ejecuta install después de
actualizar `daimon` para refrescar el contenido.

## Verificar

```sh
daimon status
```

`daimon status` reporta la salud de captura con honestidad, incluidas fallas,
omisiones y crashes. Una captura fallida recibe un único reintento
automático: el siguiente inicio de sesión lanza `daimon heal` en segundo
plano, que re-serializa la sesión fallida más reciente cuya transcripción
sigue en disco, una sola vez por sesión. Una segunda falla queda listada en
`daimon status` como "retry attempted, still failing" hasta que ejecutes
`daimon heal --force`. Termina una sesión -> se escribe un checkpoint;
inicia la siguiente -> aparece el briefing.
