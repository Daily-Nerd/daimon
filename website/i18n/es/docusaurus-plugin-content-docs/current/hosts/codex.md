---
description: "Configura daimon en Codex. Captura en SessionEnd, cobertura con Stop throttled, parseo del rollout, y una nota honesta sobre el alcance real de la validacion."
---

# Codex

Codex está verificado a nivel de código, con tests unitarios
(`test_codex_hooks.py`), y validado en vivo del lado de captura: sesiones
reales de Codex se serializan a checkpoints desde el 2026-08-06 — el log de
serialización del maintainer registra capturas tanto de `codex-session-end`
como de `codex-stop` con throttling desde transcripts de rollout, y hay
checkpoints en registro cuyo id de sesión es el archivo de rollout. El parser
de transcripts sigue el formato de rollout de Codex a medida que deriva (los
eventos `item_completed` de 0.147.0 se manejan desde daimon 0.27.0). Alcance
declarado con honestidad: la validación tiene la profundidad de una sola
máquina del maintainer, no de una flota.

## Instalación

Agrega el ciclo de captura -> inyección de Daimon a Codex desde el paquete
publicado (sin necesidad de clonar el repo):

```sh
daimon hooks install codex
```

Esto copia los cinco scripts de hook y los módulos que comparten a
`~/.codex/hooks/` y registra `SessionStart`, `SessionEnd`, `Stop`,
`PreToolUse` y `UserPromptSubmit` en `~/.codex/hooks.json`, preservando
cualquier entrada no relacionada que ya exista. Es idempotente — re-ejecútalo
después de cada `uv tool upgrade daimon-briefing` para refrescar los scripts
y que coincidan con el CLI instalado. Tras instalar, abre `/hooks` en Codex
para revisar y confiar en las definiciones de hooks — Codex omite las
definiciones no confiadas hasta que lo hagas.

Una copia instalada obsoleta sigue *funcionando* con el comportamiento viejo,
así que la deriva es invisible. Ejecuta `daimon hooks status` para auditar
las copias instaladas contra las versiones empaquetadas
(CURRENT/STALE/MISSING, más el estado de registro en `hooks.json`); la
auditoría también cubre el wrapper MCP (abajo), no solo los cinco scripts de
hook. Sale con código distinto de cero cuando algo derivó, y `daimon hooks
install codex` lo refresca en el lugar.

Requiere el CLI `daimon` en el `PATH` (el alias obsoleto `daimon-briefing`
también funciona como respaldo):

```sh
uv tool install 'daimon-briefing[pretty]'
```

### Instalación manual (desde un clon)

Trabajando desde un checkout del código, el gestor de ciclo de vida
independiente ofrece la misma integración más `uninstall` y `status`:

```sh
python3 hook/codex-hooks.py install   [--dry-run]
python3 hook/codex-hooks.py uninstall [--dry-run]
python3 hook/codex-hooks.py status
```

## Qué hace cada script

- **`daimon-codex-session-end.py`** — hook `SessionEnd`. Serializa la sesión
  terminada en segundo plano cuando Codex la cierra de forma ordenada.
- **`daimon-codex-session-start.py`**: hook `SessionStart`. Ejecuta `daimon brief
  --label` para el `cwd` del payload y devuelve la salida como JSON
  `additionalContext` de Codex, así el briefing se inyecta como contexto de
  desarrollo. El CLI elige el checkpoint e imprime la línea de etiqueta; el
  hook no decide nada (las reglas de fallback están en la
  [página de Claude Code](claude-code.md)).
- **`daimon-codex-user-prompt-submit.py`**: hook `UserPromptSubmit`, medido
  en vivo en Codex CLI 0.153.1: dispara una vez por cada prompt del usuario y
  su salida estándar en texto plano llega al modelo, sin necesitar el sobre
  `additionalContext`. Codex ya recibe su briefing desde `SessionStart`
  arriba, así que este hook lleva solo la inyección de recall: el puntero
  proactivo "trabajaste en esto antes", delegado a `daimon recall-inject`
  igual que los hooks de prompt de Claude Code y Kimi, más la entrega de
  pedidos en vivo opcional (#756).
- **`daimon-codex-stop.py`** — hook `Stop`. Codex expone `Stop` a nivel de
  turno, no como un evento limpio de fin de sesión, así que este hook
  serializa de forma oportunista y está regulado por
  `DAIMON_CODEX_MIN_SERIALIZE_INTERVAL` (por defecto `300` segundos por
  sesión). Ponlo en `0` para serializar cada turno, o pon
  `DAIMON_CODEX_SERIALIZE_ON_STOP=0` para desactivar la captura de Codex
  dejando instalada la inyección del briefing.

- **`daimon-codex-pre-action.py`** — hook `PreToolUse`, matcher `Bash|shell`.
  **Este es el primer hook de daimon que puede hacer fallar una acción del
  anfitrión.** Antes de que corra un comando de shell, corre contra él los
  checks armados de este proyecto y devuelve el rechazo estructurado de Codex
  cuando un check ratificado con intención `enforce` reporta una violación o
  daimon no pudo leer lo que el comando envía. Codex no documenta ningún canal
  para una advertencia, así que la intención `warn` degrada acá a
  `record-only`: la corrida queda en el registro y no se muestra nada. Sale
  con 0 en todos los caminos. Mira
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

La documentación de Codex señala que `transcript_path` se provee por
conveniencia pero su formato no es una interfaz estable. El parser JSONL de
Daimon es deliberadamente best-effort e ignora filas desconocidas en lugar de
tratar JSON crudo como texto del transcript.

## Importar sesiones pasadas

`daimon import --project <dir>` descubre por sí solo los rollouts de Codex:
lista `$CODEX_HOME/sessions` y `archived_sessions` (`~/.codex` por defecto) y
compara cada rollout por el `cwd` que registró su fila `session_meta`; un
rollout presente en ambas raíces cuenta una sola vez.
[Importar sesiones pasadas](../guides/import-past-sessions.md)
recorre una corrida entera; la [guía de importación](../guides/import-past-sessions.md)
enumera los rechazos.

## Serializar en la CLI de Codex

Daimon serializa con el backend de modelo que hayas configurado. Un host que
corre Codex y quiere que la llamada de serialización use su propio runtime y su
propia credencial de Codex nombra el backend:

```sh
export DAIMON_LLM_BACKEND=codex-cli
```

Solo el nombre lo elige. Un `codex` que casualmente esté en el `PATH` nunca se
adopta, y que los hooks de Codex definan `DAIMON_CAPTURE_HOST=codex` tampoco lo
implica.

La llamada es `codex exec` con el prompt por stdin, en un directorio de trabajo
descartable y con sandbox de solo lectura. No guarda sesión (`--ephemeral`, que
se agrega solo cuando `codex exec --help` lo lista, así la llamada nunca deja un
archivo rollout que el barrido de Codex vuelva a serializar), no carga tu
`config.toml`, ni las reglas de execpolicy, ni los docs del proyecto, y lee la
respuesta final de stdout. No se fija ningún modelo salvo que un host declare
uno (ver [Modo host](#modo-host)): responde el predeterminado de Codex. Para este backend no se registra conteo de tokens.

El entorno que pasa tu host llega al hijo sin cambios: `CODEX_HOME`, `HOME` y
cualquier override del endpoint de refresco. Daimon agrega solo `DAIMON_DISABLE=1`
y nunca escribe ni refresca una credencial. Mantener la credencial al día, y
evitar que el hijo la refresque, queda del lado del host.

Una captura sobre Codex 0.171.0 mostró que la llamada no escribe un archivo de
rollout y no modifica `auth.json`. Codex sí escribe sus propios archivos de
trabajo en `CODEX_HOME` en cada ejecución: logs y bases SQLite de estado, y un
caché de modelos, además de cachés de plugins y skills y un id de instalación en
la primera ejecución. Un host que necesite el home intacto más allá de la
credencial debería apuntar el `CODEX_HOME` de la llamada de serialize a un home
que el host prepare.

### Modo host

Un host que ejecuta daimon como proceso hijo, y cuyo agente líder es dirigido
por transcripciones en las que no confía, puede fijar todo lo que ejecuta la
llamada. Lo declara solo en el entorno del proceso (nunca en `~/.daimon/env`,
para que un archivo que el líder puede escribir no lo cambie):

| Variable | Valor |
|---|---|
| `DAIMON_LLM_HOST` | `1` |
| `DAIMON_LLM_BACKEND` | `codex-cli` |
| `DAIMON_LLM_HOST_PROGRAM` | ruta absoluta del binario `codex` que el host verificó, un archivo real llamado `codex` |
| `DAIMON_LLM_HOST_MODEL` | el nombre del modelo, que se pasa con `-m` |
| `DAIMON_LLM_HOST_CONFIG_HOME` | ruta absoluta de un directorio del host con el `config.toml` y el login |
| `DAIMON_LLM_HOST_CONFIG_SHA256` | sha256 de ese `config.toml` (obligatorio) |
| `DAIMON_LLM_HOST_PROGRAM_SHA256` | sha256 del binario (opcional) |

Daimon entonces ejecuta `<programa> exec --ephemeral --strict-config -m <modelo>
--ignore-rules --skip-git-repo-check -s read-only -c project_doc_max_bytes=0 -`,
con `CODEX_HOME` apuntando al directorio declarado y sin ninguna otra variable
`CODEX_*` ni `OPENAI_*` en el hijo. No se pasa `--ignore-user-config`, así que
rige el `config.toml` que escribió el host; `--strict-config` rechaza las claves
que no conoce. O se niega antes de enviar nada, con un motivo cerrado de
`api.HOST_PRESET_REASONS`, y nunca recurre a un `codex` del `PATH`, a otro
backend, al modelo por defecto de Codex ni a quitar `--strict-config`.

En modo host un `DAIMON_LLM_COMMAND` o `DAIMON_LLM_COMMAND_FALLBACK` explícito se
ignora, con una sola línea de aviso en el log, porque un host suele reenviar su
propio entorno. La transcripción solo pasa por el programa fijado: ningún
comando de rescate, backend HTTP ni elección `auto` puede recibirla.
`DAIMON_LLM_BACKEND` debe nombrar el preset; `auto` u otro valor se niega con
`backend-not-preset`.

Una ejecución rechazada es una serialización fallida común con la causa
`host-preset`: la línea de resultado dice `error: [cause=host-preset] ...`,
`api.serializes` devuelve la fila con `cause` en `host-preset`, y
`daimon status` y `daimon configure --check` informan el motivo en vez de fallar.
Un host puede preguntar antes de arrancar el hijo con `api.host_preset()`, que
devuelve el plan o lanza la misma negativa ([referencia](../reference/python-api.md)).

El login es el `auth.json` que el host dejó en el directorio declarado. Daimon
nunca lo escribe y no pasa ningún descriptor de credencial a Codex, así que
`api.credential_fd_names()` sigue vacío para este backend y el campo
`credential` del plan dice `config-home`.

Lo que daimon comprueba: que el programa sea una ruta absoluta a un archivo
regular (no un enlace simbólico), ejecutable, sin escritura para grupo ni otros y
llamado `codex`; que el modelo sea una sola palabra simple; que el directorio sea
un directorio real tuyo que otros no puedan escribir, con un `config.toml`
regular cuyo sha256 sea el declarado en el momento de cada llamada; el hash del
binario cuando se declaró; y que `codex exec --help` liste `--ephemeral`, porque
una llamada que no puede evitar el archivo de sesión se rechaza, no se degrada.
El modo host necesita un host POSIX.

Lo que daimon no puede comprobar y debe cubrir el sandbox del host: que el agente
líder, que corre con el mismo usuario, no pueda editar el binario, el directorio
ni el entorno entre la comprobación y el exec (un cambio en ese intervalo es
posible); que `config.toml` de verdad apague herramientas, plugins y MCP (daimon
no lo interpreta); y que el binario sea la versión de Codex que el host verificó.
Un lanzador que necesite `node` en el `PATH`, o un shim de npm o Homebrew, no se
puede declarar: deja el binario real. Las opciones de arriba se escribieron contra
la ayuda de Codex 0.171.0; confírmalas en la versión que fijes.

### Qué puede leer un host cuando la credencial es rechazada

Una llamada al modelo que falla es una serialización fallida común, con una
sola diferencia: cuando la salida de Codex dice que la credencial fue rechazada,
la falla lleva la causa `auth`. Las negativas del modo host llevan en cambio la causa `host-preset`.

- La línea de resultado en `serialize.log` dice `error: [cause=auth] ...`.
- `api.serializes` devuelve la fila con `state` `failed` y un campo final
  `cause` en `auth`. Es `None` para cualquier otra falla y cualquier otro estado.
- El código de salida sigue siendo `1`.
- La llamada no se reintenta sobre su salida y nunca se le pasa a un comando de
  rescate, que correría tu transcripción con otra credencial.

Cuando el host arregló la credencial, `daimon heal` reintenta la sesión. Un
mensaje que daimon no reconoce se lee como una falla común, sin causa.

## MCP

`daimon hooks install codex` también registra el [servidor MCP](../reference/mcp)
de solo lectura en `[mcp_servers.daimon]` dentro de `~/.codex/config.toml`,
junto al registro de hooks de arriba. Esa tabla apunta a un script wrapper
copiado bajo `~/.codex/hooks/`, auditado por `daimon hooks status` igual que
los cinco scripts de hook. `daimon hooks remove codex` retira la tabla y
borra ese wrapper con ella, dejando intactos los scripts de hook y su
registro en `hooks.json`. Una vez que la tabla existe, el puntero de recall
(la línea "trabajaste en esto antes" por prompt, emitida por
`daimon-codex-user-prompt-submit.py` arriba) nombra la herramienta
`daimon_recall` en lugar del comando de shell `daimon recall "..."`.

## Enséñale el protocolo al agente

```sh
daimon skill install codex       # bloque gestionado en ~/.codex/AGENTS.md
```

Install entrega dos cosas. El protocolo compacto va en un bloque gestionado
de `AGENTS.md` (el archivo que Codex lee en cada prompt, con un tope de
bytes). El flujo de checkpoint en sesión, `daimon-end`, se escribe como skill
en `~/.agents/skills/daimon-end/SKILL.md` (`<repo>/.agents/skills/daimon-end/SKILL.md`
con `--project`), los directorios donde Codex busca skills.

Codex no usa `/daimon-end`. Escribe `$daimon-end`, o elígela en el selector
`/skills`.

En el archivo compartido `AGENTS.md`, daimon solo toca su propio bloque
marcado. `daimon skill uninstall codex` elimina exactamente ese bloque y la
carpeta `daimon-end/` que escribió, y nada más del directorio de skills.
Re-ejecuta install después de actualizar `daimon` para refrescar el
contenido.

## Verificar

```sh
daimon status
```

`daimon status` reporta la salud de captura con honestidad, incluidas fallas,
omisiones y crashes.
