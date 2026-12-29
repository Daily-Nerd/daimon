---
sidebar_position: 7
description: "Lo que puede llamar un proceso anfitrión: reglas desde un host, la promesa de estabilidad, la superficie git sellada y los lectores del briefing."
---

# API de Python

Un proceso anfitrión que embebe daimon llama a la biblioteca directamente. Esta página lista las llamadas con las que puede contar.

## Reglas desde un proceso anfitrión

La CLI emite solo dos canales: `cli-tty` (una terminal interactiva) y `cli-agent` (`--by agent`). Nunca va a tener una bandera para los otros dos canales humanos, `ui` y `signed`, porque una bandera que un agente pudiera pasar desde un shell sería un canal humano autodeclarado. Esos dos existen para un proceso anfitrión que tiene la autoridad por sí mismo, un operador que verificó por fuera, y se escriben por la librería, en el mismo proceso:

- `daimon_briefing.refutations.ratify(refutation_id, channel="signed", note="...", project_dir=...)` activa una regla propuesta. `channel` es el canal que el anfitrión observó, uno de `ui` o `signed`; cualquier otro nombre se rechaza. Citá la prueba de la acción del operador en la evidencia de la regla (`url:`, o `receipt:` cuando exista la firma). El `check_sha256=` opcional fija el cuerpo del check que el operador vio, igual que la clave del texto de la regla; una regla sin check se activa con ese campo vacío. Una regla que lleva un check se activa solo mediante un ratify que pase el pin del check que mostró; un revise en proceso desde un canal humano que entrega un check nuevo lo arma tal cual, así que la confirmación queda a cargo del anfitrión.
- `daimon_briefing.refutations.listing(states={"active"}, polarity="ruling", project_dir=...)` y `daimon_briefing.briefing.active_rulings(project_dir)` leen el conjunto activo, cada fila con `subject`, `scope`, `anchors`, `activation_channel`, `evidence` y el texto de la regla. Los `anchors` son cadenas libres que se fijan con `ruling propose --anchor`; un anfitrión que aplica reglas por mensaje compara contra ellos y decide por su cuenta qué pasa.
- Estos dos lectores ahora difieren. `listing` se queda en el propio bucket de este proyecto, y solo sus filas alimentan el manifiesto de checks que lee un hook del anfitrión, así que un check nunca se arma dos veces bajo el mismo proyecto. `active_rulings` es la vista combinada que renderiza un briefing: las propias filas de este proyecto más cada regla activa de una capa por encima de él, capas primero, la propia gana ante un id compartido, una fila heredada de política de pedidos se descarta en lugar de renderizarse, y cada fila de capa lleva `inherited_from` con el directorio absoluto de donde vino. `daimon ruling list --inherited` es la forma en CLI de esa lectura combinada: sin la bandera se queda solo en el propio bucket, y con ella las filas de capa se suman después de las propias, cada una llevando `inherited_from` también en `--json`; una fila propia nunca lleva esa clave.
- `daimon_briefing.briefing.rulings_read(project_dir)` es la función hermana para un anfitrión al que una respuesta vacía no le alcanza: `active_rulings` siempre devuelve una lista simple y convierte cada falla en una lista vacía, así que un proyecto que nunca se pudo identificar, una ruta mal resuelta, un ledger ilegible y un proyecto genuinamente sin reglas se leen todos exactamente igual. `rulings_read` nunca lanza una excepción y siempre devuelve uno de cuatro valores de `state`, junto con las mismas `rows` y el `path` al que se resolvió: `"unresolved"` (ni siquiera se pudo resolver la ruta del ledger, un problema de configuración; `path` es None solo en este caso), `"no-bucket"` (la ruta se resolvió, pero nunca se escribió nada desde este proyecto), `"unreadable"` (el bucket existe pero el ledger no se pudo leer), o `"read"` (una lectura normal, incluido un bucket vacío pero limpio). `active_rulings` está construida encima, tampoco lanza excepciones nunca, y no puede desviarse de ella.

El registro se muestra como `ratified (signed)` o `ratified (ui)`, nunca como ratificado por humano sin el nivel. Nada local es infalsificable: quien tiene acceso a la máquina puede manejar una UI o abrir una terminal. Lo que el canal gana es procedencia, no prueba; falsificar cuesta una suplantación deliberada en vez de una palabra, y el canal queda auditable después.

En las dos llamadas de arriba, y en los helpers de los ledgers de refutaciones, pedidos, enmiendas y relaciones que están detrás, `project_dir` se resuelve igual que la CLI resuelve `--project`: se vuelve absoluto, se colapsan los symlinks y después se normaliza al toplevel de git. Un anfitrión parado en un subdirectorio de un repositorio lee el mismo bucket que la CLI lee desde la raíz del repositorio. `daimon_briefing.config.resolve_project_dir(path)` es la función pública que devuelve el directorio al que rutea una ruta. El store de checkpoints resuelve igual, en cada entry point público que recibe un `project_dir`, así que un checkpoint y un ruling escritos desde el mismo directorio en el mismo proceso caen en un solo bucket. `daimon_briefing.store.project_bucket(path)` devuelve el nombre del bucket que va a usar el store, para un anfitrión que quiera chequear antes de escribir. La única función que sigue siendo literal es `store.project_slug`, la transformación de caracteres que imprime `daimon slug`, que tiene que responder para una ruta que daimon nunca vio.

### Con qué puede contar un host

daimon está antes de la 1.0. Una versión que rompa algo de lo descrito acá llega como un salto de versión **menor**, no mayor, así que el número de versión por sí solo no te va a avisar. Leé esa frase dos veces si estás acostumbrado al significado habitual de una versión menor.

La estabilidad no es la promesa que podemos sostener en esta etapa. La visibilidad sí. Cualquier cambio en las llamadas de arriba, en los nombres de canal aceptados, en los textos de activación que se muestran, o en los campos de fila que se listan abajo, sale como un commit que rompe compatibilidad, y por lo tanto aparece bajo `### ⚠ BREAKING CHANGES` en `CHANGELOG.md`, con prosa que dice qué se movió y qué hacer al respecto.

Entonces: fijá una versión exacta y leé esa sección de `CHANGELOG.md` antes de pasar a otra.

Los campos de fila que lee un host son el id del registro, su estado, asunto, alcance, anclas, la activación que se muestra y el canal por el que llegó, la lista de evidencia, y el texto de la regla. Los dos lectores de arriba devuelven el mismo conjunto.

Deliberadamente fuera de la promesa: el orden en que vuelven las filas, la redacción de diagnósticos y líneas de log, el texto del mensaje de un error lanzado (usá el tipo de excepción en su lugar), y todo lo que no esté nombrado en esta página. Que se pueda importar no es lo mismo que que esté documentado.

### Qué rutas de módulo son estables para importar

Una ruta de módulo es estable para importar cuando `import daimon_briefing.<nombre>` sigue funcionando entre versiones. Estos módulos lo son: `amendments`, `api`, `briefing`, `bucket_tools`, `channels`, `checks`, `checks_host`, `checks_runtime`, `cli`, `config`, `forget`, `hostgit`, `identity`, `ids`, `ledger`, `marks`, `normalize`, `peer_messages`, `peer_reports`, `pending`, `recall`, `recall_telemetry`, `refutations`, `requests`, `serializer`, `store`, `surfaces`, `testing`, `transcript`, `trust` y `view`. Un módulo de esta lista que crece demasiado pasa a ser un paquete con el mismo nombre y sigue definiendo cada nombre que define hoy, así que `requests.recipient_join` sigue siendo una función definida en `requests`, algo que le importa a un host que la parchea en sus tests. Una ruta estable nunca se convierte en alias de otro módulo. Cualquier otro módulo bajo `daimon_briefing` puede moverse o cambiar de nombre en cualquier versión menor, sin alias, y las notas de la versión listan la ruta vieja y la nueva. Los nombres dentro de un módulo estable están cubiertos solo por las reglas de arriba: un nombre que esta página no describe puede cambiar en una versión menor, y el cambio se anuncia como un commit que rompe compatibilidad solo cuando esta página lo describe.

## Loops adeudados

`api.open_loop(project, text, parent=None, blocked_by=None, session=None)` abre un loop a mitad de sesión en el nivel agente y devuelve `Opened(loop_id, already_open)`. Un loop abierto así es trabajo adeudado: el arrastre nunca lo descarta por antigüedad, nunca lo cuenta contra `DAIMON_CARRY_MAX` y nunca lo funde con uno parecido, hasta que exista una fila de cierre. El límite está en la puerta: se lanza `LoopCapReached` cuando el proyecto ya debe `DAIMON_CARRY_MAX` loops.

`api.block_loop(project, loop_id, blocked_by)` dice de qué espera un loop, o una solicitud que el proyecto aceptó y todavía debe (`q-...`): un id de solicitud (`q-...`) que el proyecto conoce, un id de loop vivo (`o-...`) o un id de decisión que espera en su cola. Gana la última declaración, una lista vacía la borra, y `LoopBlockerRefused` nombra un id que la puerta no acepta (desconocido, el propio loop, un ciclo, más de ocho). Es una fila propia de nivel agente y no cierra nada. Para una solicitud también registra una nota `replied` que nombra los bloqueos, solo cuando el conjunto cambió.

`api.loops(project)` es la lectura: una tupla de `LoopRow(loop_id, state, text, opened_at, closed_at, opened_tier, parent, blocked_by)`, la más antigua primero, solo del bucket propio de ese proyecto. `state` se deriva al leer y nunca se guarda:

| state | significado |
|---|---|
| `ready` | abierto, nada lo bloquea |
| `blocked` | un bloqueo no se liberó, o ya no se resuelve |
| `claimed` | un agente dijo que está hecho y nadie lo verificó |
| `done` | hay una fila de cierre vigente |
| `dropped` | abierto, sin cerrar, y ya no está en el último checkpoint |
| `cycle` | sus bloqueos vuelven a él (un ledger editado a mano) |

Cada `Blocker(id, kind, state, tier)` tiene un `kind` de `request`, `loop` o `decision`. Una solicitud libera el loop cuando está `done`, no cuando está `accepted`. `text` es None para un loop que el lector no puede ver, y un loop olvidado no se lista. Se lanza `LoopsUnreadable` cuando el ledger de eventos no se puede leer, nunca una tupla vacía. No hay herramienta MCP para loops.

## Verificaciones de reglas

`api.ruling_checks(project_dir=None)` dice qué hizo la verificación de cada regla en un proyecto: qué reglas llevan una verificación, si está armada, qué entrega cada host para ella y cuántas veces corrió según el registro de ejecuciones. Devuelve `RulingChecks(log_state, window_since, rows, machine_hooks, counted_since, since_complete)`, y `rows` es una tupla de `RulingCheckRow`, una por regla y host:

`RulingCheckRow(ruling_id, host, lifecycle, intent, mode, fired, clean, violation, unresolved, other, denied, last_fired, inherited_from, since_fired, since_clean, since_violation, since_unresolved, since_denied)`

Las filas cubren cada regla del proyecto que lleva una verificación, en cualquier ciclo de vida, por cada host para el que daimon tiene un perfil (un host que no puede entregar la verificación es una fila `unsupported` explícita), más las reglas con verificación que tiene una capa por encima del proyecto, en cualquier ciclo de vida: una regla de capa que se retiró conserva su fila, marcada `disarmed` con su `inherited_from` y los disparos que registró. Si el proyecto tiene una copia activa de la misma regla, gana su fila. Un host que el registro nombra para una regla pero que no tiene perfil recibe una fila extra con el modo `unknown`, de modo que sus cuentas se muestran y no se descartan.

| Campo | Valores |
|---|---|
| `log_state` | `read`, o `absent` cuando ningún hook escribió nunca el registro (las filas se listan igual, con cuentas en cero) |
| `lifecycle` | `armed`, `disarmed`, `proposed` |
| `intent` | `enforce`, `warn`, `record-only` (cualquier otro valor se lee como `record-only`) |
| `mode` | lo que ese host entrega ahora para la intención: `unsupported`, `record-only`, `warn`, `enforce`; o `unknown` para un host visto en el registro sin perfil |

`fired` cuenta cada fila registrada. `clean`, `violation` y `unresolved` cuentan los tres resultados, `other` cuenta las filas con un resultado fuera de esos tres (`fired - clean - violation - unresolved`) y `denied` cuenta las filas en las que el hook le dijo al host que bloqueara. `denied` es una señal parcial, no una cuenta de reglas cumplidas. `last_fired` es la marca de tiempo mayor, o `""`. `inherited_from` es `""` para una regla propia del proyecto y el directorio de la capa para una heredada; el registro no lleva proyecto, así que las cuentas de una fila heredada son de toda la capa. `machine_hooks` es `(host, last_ts)` por host para las filas del registro que no nombran ninguna regla. Muestran que un hook corrió en esta máquina y no dicen nada de ninguna verificación.

Lea los números por lo que son:

- Las cuentas sin prefijo son una ventana. El registro tiene tope (se recorta a sus últimos 64 KiB al pasar de 256 KiB), cada una de esas cuentas empieza en `window_since` y un consumidor debe mostrar esa marca junto a las cuentas. `window_since` es `""` cuando el registro no existe o no tiene ninguna fila con marca de tiempo.
- Son reportadas, no probadas. El registro es un archivo plano al que cualquier proceso del mismo usuario puede agregar filas. No presente una cuenta como prueba de que una regla se cumplió.
- `since_fired`, `since_clean`, `since_violation`, `since_unresolved` y `since_denied` incluyen además las filas que el tope descartó: el recorte las acumula en un contador junto al registro antes de que desaparezcan. Empiezan en `counted_since`, la primera marca de tiempo que ese contador acumuló (`window_since` mientras no haya contador), nunca el día en que se creó una regla. Las filas descartadas antes de que existiera el contador no están. Un host que solo recuerda el contador igual recibe su fila, con las cuentas de la ventana en cero.
- Son una cota inferior y pueden bajar por un momento durante un recorte. `since_complete` es `False` cuando se sabe que les faltan filas (un hook instalado más antiguo recortó el registro, un recorte se detuvo antes de contar, el registro se borró), cuando pueden faltar filas (el contador está lleno y hubo filas que fueron a su desborde) o cuando hubo un recorte durante la lectura. `True` no prueba que no falte nada. Muestre `counted_since` junto a estas cuentas, y dígalo cuando `since_complete` sea `False`.
- `fired == 0` dice que nada corrió en la ventana. Nunca significa que la regla se cumplió. Una fila solo puede ejecutarse mientras su `lifecycle` es `armed` y su `mode` no es `unsupported`, y una fila desarmada conserva las cuentas que registró antes de desarmarse.
- Los hosts son un conjunto abierto. Un perfil nuevo agrega filas, así que no asuma una lista fija.
- Solo vuelven ids y cuentas, nunca el texto de una regla.

`RulingChecksUnreadable` se lanza cuando no se puede leer el registro de ejecuciones o un libro de reglas, nunca cuentas en cero para ninguno de los dos. Un contador que existe y no se puede leer, o que escribió un daimon más nuevo, también la lanza. Un checkout rechazado lanza `ProjectRefused` como los demás lectores de proyecto. No hay un número de formato aparte. Un campo nuevo se agrega después de los existentes con un valor por defecto, en una versión común, así que lea los campos por nombre y nunca desempaquete una fila por posición. Cualquier otro cambio en estos nombres, campos o valores de código se publica como un commit que rompe compatibilidad, y el host fija una versión exacta. No existe herramienta MCP para esto. `daimon ruling checks --json` es una vista de las mismas filas.

## Decisiones desde un host

Un host que le muestra una solicitud a una persona, espera y después registra su decisión puede decir "solo si la solicitud sigue como la mostré". `daimon_briefing.requests.accept`, `reject`, `needs_info`, `suppress` y `done` aceptan un argumento opcional `expected_version`, solo por nombre: el `updated_event_id` que el host leyó en el registro (de `join`, `listing`, `inbox`, o `request list|inbox --json`). Leelo de nuevo al mostrar la solicitud y devolvé exactamente ese string. Es el id de la última fila que movió la solicitud, así que también cambia cuando un agente presenta una declaración de cierre, cuando llega una respuesta o cuando un segundo needs-info reemplaza la nota del primero, y nada de eso cambia el estado ni la revisión.

```python
from daimon_briefing import requests

try:
    event_id = requests.needs_info(
        request_id, channel="ui", note="which branch?",
        project_dir=project, expected_version=record["updated_event_id"])
except requests.RequestMoved as moved:
    # no se escribió nada: mostrá moved.current_state y preguntá de nuevo
    ...
```

- `RequestMoved` es una subclase de `RequestError`, así que un `except RequestError` existente también la atrapa. Trae `request_id`, `expected_version`, `current_version`, `current_state` y `current_revision`; ramificá por la clase y estos campos, nunca por el mensaje.
- Un pin que no es un id de evento (32 hex en minúscula) es un `RequestError` común. Una solicitud cuyo último cambio es anterior a los ids de evento no tiene versión, y un pin sobre ella se rechaza con un `RequestError` común. Ninguno escribe nada.
- Una solicitud que el proyecto no puede resolver (la solicitud no existe, o no se puede leer un registro que la tendría) rechaza una decisión con pin. Eso incluye a una persona que decide desde un proyecto que no es ni el remitente ni el destinatario: la versión se lee por el registro del remitente.
- El pin se guarda en la fila de la decisión como `expected_version`. Cuando daimon pliega el registro, aplica la fila solo si la solicitud, plegada en orden justo antes de ella, tiene esa versión. Si no, la fila se ignora con el motivo `expectation_moved`. Vale sin importar en el registro de qué proyecto esté la fila, en qué orden se lean los archivos, y para una fila escrita con `requests.append`.
- Llamar sin pin se comporta como siempre.

Una llamada que vuelve escribió una fila. No dice que la fila haya tenido efecto: una decisión que pasó el chequeo y después perdió una carrera con un cambio desde el registro de otro proyecto queda en el registro pero ignorada. Después de escribir, leé el efecto del id de evento devuelto y tratá todo lo que no sea `landed` como no registrado:

```python
record = requests.recipient_join(project_dir=project)[request_id]
effect = record["row_effects"][event_id]   # {"effect": "landed"|"ignored"|..., "reason": ...}
```

`requests.effect_line(request_id, effect)` lo redacta para una persona. Una versión anterior a este cambio ignora el campo, así que en un home sincronizado con una versión vieja el chequeo al escribir es la única protección en esa máquina. Un host que pasa `expected_version` a un daimon más viejo recibe un `TypeError` por el argumento desconocido.

## Decisiones de enmiendas desde un host

Un host que le muestra una enmienda a una persona y registra la respuesta puede decir "solo si sigue como la mostré". `daimon_briefing.amendments.ratify` y `reject` aceptan un argumento opcional `expected_version`, solo por nombre: el `history_count` que el host leyó en el registro (de `amendments.get`, `records`, o `daimon amend list --json`). Es un entero positivo y crece de a uno con cada fila registrada sobre la enmienda que la cambia, una verificación mecánica incluida. Una decisión humana que el pliegue ignora (ver abajo) no la mueve.

```python
from daimon_briefing import amendments

try:
    amendments.reject(
        amendment_id, channel="ui", note="not what happened",
        project_dir=project, expected_version=record["history_count"])
except amendments.AmendmentMoved as moved:
    # no se escribió nada: mostrá moved.current_state y preguntá de nuevo
    ...
except amendments.AmendmentClosed as closed:
    # ya está ratificada o rechazada: no hay nada que hacer
    ...
```

- Los dos chequeos corren antes de escribir la fila (una vez al principio y otra bajo el candado del registro, sobre una lectura nueva), así que quien pierde una carrera recibe el error tipado y no se escribe nada. El registro mismo sostiene la misma regla: el pin se guarda en la fila del decisión como `expected_version`, y cuando daimon pliega el registro aplica un ratify o reject solo si la enmienda sigue candidata o verificada y, en una fila con pin, sigue en esa versión. Una fila que perdió una carrera, o que otro escritor agregó directo, se conserva y se ignora, así que un decisión tardío nunca reabre una enmienda cerrada.
- `AmendmentMoved` trae `amendment_id`, `expected_version`, `current_version` y `current_state`. `AmendmentClosed` trae `amendment_id` y `current_state`. Las dos son subclases de `AmendmentError`, así que un `except AmendmentError` existente también las atrapa. Ramificá por la clase y estos campos, nunca por el mensaje.
- `reject` rechaza una enmienda que no sea candidata ni verificada, como `ratify` siempre hizo: una enmienda ya ratificada o ya rechazada se rechaza con `AmendmentClosed`. Antes, un reject sobre una enmienda ratificada la pasaba a rechazada.
- Un pin que no es un entero positivo es un `AmendmentError` común. Llamar sin pin aplica solo el chequeo de estado.
- Una llamada que vuelve escribió una fila. `amendments.row_effect(record, event_id)` dice si contó: `{"effect": "landed"}` o `{"effect": "ignored", "reason": "expectation_moved" | "record_closed"}`, leído de `row_effects` de un registro recién leído. El id de evento de un decisión está en su fila del registro (`daimon amend list --json`).
- `ratify_many` y `reject_many` (lo que llaman `daimon amend ratify|reject`) validan todos los ids primero y además revisan cada fila bajo el candado. No aceptan pin.

### El mismo pin en relaciones, confianza y refutaciones

`relations.confirm`, `reject` y `retract`, `trust.confirm`, `dismiss` y `release`, y `refutations.ratify`, `overturn` y `retire` aceptan el mismo argumento opcional `expected_version`, solo por nombre: el `history_count` que el host leyó en el registro. Las reglas son las de arriba, con los estados de cada registro:

- Cada registro escribe sus transiciones humanas permitidas como una sola tabla junto a sus estados (`HUMAN_TRANSITIONS` en `relations`, `trust`, `refutations` y `amendments`). El pliegue y el chequeo temprano leen esa tabla, y una fila de decisión que la tabla no permite, o que tiene pin de otra versión, se conserva y se ignora. `row_effect(record, event_id)` lo informa igual.
- Una persona puede seguir revirtiendo la decisión sobre una relación (confirmar tras rechazar, rechazar tras confirmar); lo que una relación rechaza es cualquier decisión sobre una relación retractada, hasta que una propuesta nueva la revive. Confianza acepta confirm y dismiss sobre una candidata y release sobre una cuarentena activa. Refutaciones aceptan ratify y overturn sobre un registro candidato o activo, y una regla activa necesita una revisión pendiente para que un ratify haga algo.
- Los errores son `RelationMoved` y `RelationClosed`, `TrustMoved` y `TrustClosed`, `RefutationMoved` y `RefutationClosed`, cada uno subclase del error de su módulo (`RelationError`, `TrustError`, `RefutationError`). `Moved` trae `record_id`, `expected_version`, `current_version` y `current_state`; `Closed` trae `record_id` y `current_state`. Ramificá por la clase y los campos, nunca por el mensaje.
- Una sola regla para los cuatro registros, escrita una vez en `verdicts.settle`: una decisión humana que cuenta sube `history_count` de a uno, y una ignorada lo deja como estaba. Una decisión tardía nunca cambia la versión a la que fija un lector posterior. (En enmiendas, relaciones y confianza una fila ignorada antes contaba; ya no, así que una versión leída antes de actualizar puede diferir de la del mismo registro leída después, y un pin sobre ella se rechaza como movido.)
- Otras dos decisiones humanas aceptan el pin: `refutations.revise(..., ratified=True)` en un canal humano (incluida una persona que revisa una regla activa) y `trust.propose(...)` en un canal humano que reabre como activa una cuarentena descartada o liberada. Pasá el `history_count` que leíste en el registro; `RefutationMoved` o `TrustMoved` se lanza antes de escribir nada, y de nuevo bajo el candado del registro. El pin se guarda en la fila solo en estas llamadas, y el pliegue ignora una fila con pin cuyo registro se movió, con el motivo `expectation_moved`, así que no edita ni activa. Una llamada sin versión se comporta como antes.
- Un pin solo tiene sentido donde hay una decisión sobre una versión. Un `revise` sin activación (canal de agente, o una persona sin `ratified`) y un `propose` sobre un valor que todavía no tiene registro, o desde un canal de agente, no la tienen, así que pasar `expected_version` ahí lanza `RefutationError` o `TrustError` y no escribe nada, en vez de ignorar el pin.

## Recall por sesión

`api.recall_by_session(session_ids)` dice cómo sirvió el recall a cada id de sesión de una lista. El id es el texto que el host le dio a `daimon recall-inject --session`, desde su hook de prompt o al ejecutar el comando por su cuenta. `daimon brief`, `daimon recall` y `daimon serialize --session` no registran ningún id de sesión en este registro, así que una sesión atendida solo por esos comandos queda ausente. La llamada lee el registro de entregas de recall y devuelve `RecallBySession(log_state, earliest_ts, sessions, invalid, invalid_count, retention_days)`. `sessions` asocia cada id (limpio: sin espacios alrededor, sin duplicados, en el orden de entrada) con:

`SessionRecall(injections, items_pushed, pulls, pulls_empty, items_pulled, first_ts, last_ts, project)`

| Campo | Significado |
|---|---|
| `injections` | empujes de recall que entregaron al menos un ítem a la sesión |
| `items_pushed` | ítems entregados por esos empujes |
| `pulls` | búsquedas de recall que hizo la sesión y se le atribuyeron |
| `pulls_empty` | de esas, búsquedas que no devolvieron ningún ítem |
| `items_pulled` | ítems devueltos por esas búsquedas |
| `first_ts`, `last_ts` | primer y último evento registrado, `YYYY-MM-DDTHH:MM:SSZ` UTC, `""` si ninguna marca de tiempo se puede leer |
| `project` | el slug de proyecto que daimon resolvió para la sesión viva, o `None` en filas escritas antes de que daimon lo registrara |

Un id sin ningún empuje registrado no es una clave, así que una vida ausente nunca se lee como cero. Una sesión en la que el recall corrió y no entregó nada está presente, con contadores en cero y sus marcas de tiempo. Una sesión que solo buscó no aparece: una búsqueda nunca se atribuye a una sesión a la que daimon no empujó nada. Los ids que no son ids de sesión válidos (letras, dígitos, `.`, `_`, `:`, `-`, como máximo 128) no se consultan: `invalid` guarda los primeros 100 e `invalid_count` el total. Una cadena suelta lanza `TypeError`, y una lista vacía es una sonda válida de `log_state` y `earliest_ts`.

| `log_state` | Significado |
|---|---|
| `read` | todas las líneas del registro se pudieron leer |
| `degraded` | hay líneas cortadas o ilegibles; se sirven las filas que sí se leen |
| `absent` | no hay registro |

Lea los números como lo que son:

- Son cotas inferiores. Los eventos se cuentan con resolución de un segundo, así que dos búsquedas en el mismo segundo por la misma superficie cuentan una, y una escritura fallida no deja fila.
- Son reportados, no probados. El registro es un archivo de texto, y el id de sesión de una búsqueda lo aporta el agente.
- El registro conserva unos `retention_days` de filas (el recorte se ejecuta con 14 días de holgura) y `earliest_ts` es su marca más antigua. Avanza entre llamadas, así que no la guarde en caché. Un id ausente significa "ninguna entrega registrada" solo para una vida que empezó en `earliest_ts` o después. Para una vida que empezó antes la respuesta es "no se puede saber", y un id presente tiene contadores recortados.
- La lectura es del directorio de registros de este proceso. Si sus hooks escriben bajo otro `DAIMON_LOG_DIR` (un sandbox, otro home), la respuesta es `absent` o no tiene claves.
- `project` se deriva de una ruta local, así que puede contener un nombre de usuario.
- No se devuelve texto de recall, texto de consulta ni ids de ítems.

`RecallBySessionError` (un `RuntimeError`) lleva `.code`: `tenant_scoped` cuando el proceso tiene `DAIMON_TENANT_SCOPED` activado, rechazado antes de leer nada porque el registro no aísla inquilinos, o `unreadable` cuando el registro no se puede leer. Ninguno es un resultado vacío. No hay número de formato: un cambio en estos nombres o códigos se publica como un commit incompatible, y el host fija una versión exacta.

## Leer un briefing

`api.render_briefing(project_dir, now=None, loops_pointer=False)` devuelve el texto que `daimon_brief` devuelve por MCP: el batón, una advertencia de formato de versión, las reglas vigentes, el conteo de decisiones, los cuatro paneles de pedidos, el cuerpo y el pie de lo retenido, con el mismo compositor que usa `daimon brief`. Devuelve un `RenderedBriefing(text, state, notes, ..., printed)` y nunca lanza; un fallo es el estado `unavailable`. Los paneles pertenecen al proyecto en el que corre el proceso (`DAIMON_PROJECT_DIR`, o el directorio de trabajo): la ruta de cualquier otro proyecto no muestra ninguno y no marca nada como visto, y la parte `(N elsewhere)` del conteo de decisiones solo aparece con `DAIMON_MODEL_CROSS_PROJECT`. El render es siempre el determinista, diga lo que diga `DAIMON_LLM_BRIEFING`.

Acá leer no está libre de registro. Una API de host no tiene un punto posterior, así que el retorno es el límite de entrega: `render_briefing` marca como vistas por quien las envió (una fila `surfaced` en el ledger de este proyecto) las tarjetas de pedidos y de decisiones que su texto imprimió completas, y registra las filas de evidencia del mundo que corrió cuando `DAIMON_WORLDCHECK` está activo. Una tarjeta que el presupuesto de bytes contrajo a un conteo no se marca. `api.preview_briefing` recibe los mismos argumentos, devuelve el mismo texto y las mismas tarjetas en `printed`, y no escribe nada, para quien lee un briefing sin entregárselo a un agente. `api.briefing_text` es el texto de `render_briefing`, así que también marca tarjetas.

`api.parse_briefing(text)` lee un briefing de vuelta (`api.BRIEFING_FORMAT` es su versión, 9). Además de `header`, `standing_rulings`, `items`, `warnings` y `handoff`, devuelve los pedidos, el conteo y el pie, cada campo `None` cuando el texto no tiene esa sección:

| Campo | Qué contiene |
|---|---|
| `requests`, `verdicts`, `owed`, `overdue` | Un `Panel` cada uno: `cards` (un `PanelCard` con el `request_id`, la `line` de la tarjeta y sus líneas `detail` con sangría), `more` (el conteo de `(+N more …)`), `cut` (tarjetas que un panel contraído perdió por el presupuesto) y `lines` (todas las líneas del bloque). |
| `decisions` | Un `DecisionCount(here, elsewhere)`. |
| `withheld` | Un `Withheld(resolved, quarantined)`. |
| `peers` | Un `PeerCount(taken, held)` de la línea de peers (formato 7). |
| `drift` | Un `Drift(items)` con un `DriftItem(state, text, anchor)` por cada ítem anclado cuyo código cambió (`state` es `gone` o `changed`), del bloque CODE DRIFT. Esas líneas nunca aparecen en `items`. El bloque se imprime solo para el proyecto en el que corre el proceso, y solo si es un checkout de git. |

Un panel se lee como un bloque desde su título hasta la siguiente línea en blanco, por su título y nunca por una marca, así que la flecha de un batón y la de una tarjeta de pedido no se confunden, y el texto que un par escribió dentro de una tarjeta se queda en esa tarjeta. El tipo de una línea sale de sus primeros caracteres (formato 6): una advertencia empieza con la marca de advertencia o es el título de verificar, un ítem empieza con una marca de ítem y una regla con la marca de regla, diga lo que diga su texto. Un ítem literal cuyo recibo no verifica (`[⚠ unverified (verbatim)]`) es entonces un ítem. La advertencia de formato de versión es una de las `warnings`. Los bytes de `render_briefing` son estables bajo las condiciones que lista su docstring, que ahora incluyen los ledgers de pedidos del proyecto y de los proyectos con los que intercambia pedidos, y el `now` que fija las edades de lo vencido.

`api.peer_counts()` devuelve `{"taken", "held", "note"}`: cuántos mensajes que las máquinas de otras personas le enviaron a esta están bajo custodia acá, cuántos siguen retenidos en el relay, y la nota de ledger cuando el ledger de peers no está limpio (`None` en otro caso). No lleva remitente, ni id, ni texto que un remitente haya escrito. `api.admission_epoch()` es la constante que un transporte compara para saber cuándo ofrecer de nuevo los mensajes retenidos.

`api.credential_fd_names()` devuelve los nombres de credencial que el backend configurado acepta por descriptor, en orden de preferencia: los valores que puede tomar `DAIMON_CREDENTIAL_NAME`. Está vacío cuando el backend no acepta ninguno. Se lee de las mismas tablas que comprueba serialize, así que un host lo lee en vez de mantener su propia lista. Cubre el backend primario, no un comando de rescate.

`api.host_preset()` es para un host que ejecuta daimon como proceso hijo y quiere que su hijo de serialize ejecute un preset de comando fijado. Devuelve el `HostPreset` que ejecutaría el hijo, o `None` cuando el proceso no declaró el modo host (`DAIMON_LLM_HOST=1`, que se lee solo del entorno del proceso, nunca de `~/.daimon/env`). Los campos son `backend`, `program`, `model`, `config_home`, `config_sha256`, `credential`, `command` y `argv`. `credential` dice dónde vive el login: `descriptor` (el preset lo recibe por el descriptor de credencial, ver `api.credential_fd_names()`) o `config-home` (el preset lee un archivo de login en `config_home`, que el host coloca y mantiene al día; daimon nunca lo escribe). `argv` no incluye la opción de no guardar sesión, que daimon añade cuando la ayuda del programa la lista. Cuando la declaración está incompleta o no coincide con lo que hay en disco, lanza `HostPresetRefused` con un `reason` que es uno de `api.HOST_PRESET_REASONS` (dentro de una ejecución de serialize la misma negativa es un `ChatAuthError`, así que nunca se reintenta ni se rescata): `platform-unsupported`, `backend-not-preset`, `program-missing`, `program-not-absolute`, `program-symlink`, `program-not-executable`, `program-writable`, `program-name-mismatch`, `program-hash-mismatch`, `model-missing`, `model-invalid`, `config-home-missing`, `config-home-invalid`, `config-hash-missing`, `config-hash-mismatch`, `config-unsupported`, `ephemeral-unavailable`, `isolation-unavailable`. También calcula el hash del programa cuando el host declaró `DAIMON_LLM_HOST_PROGRAM_SHA256`. No recibe argumentos y lee la declaración del entorno del proceso que la llama, así que llámala en un proceso corto iniciado con el mismo entorno exacto que recibirá el hijo de serialize. Una ejecución de serialize con la misma declaración se niega antes de ejecutar ningún programa, nunca recurre al PATH, a otro backend, a un modelo por defecto ni a un comando de rescate, y falla con la causa `host-preset` (la línea de resultado dice `error: [cause=host-preset] ...` y `SerializeRow.cause` es `host-preset`). La causa es un valor nuevo de un campo existente. [Modo host con la CLI de Codex](../hosts/codex.md#modo-host) lista los ajustes y qué comprueba daimon y qué no.

`api.event_grammar(content_type, event)` devuelve un `EventGrammar` para un evento de un tipo de contenido: los nombres de campos cerrados y de prosa (`closed`, `closed_optional`, `prose`, `prose_optional`), el límite de caracteres de cada campo de prosa (`prose_limits`) y el tope del cuerpo codificado (`max_body_bytes`). Se lee de las mismas tablas que aplica el paso de admisión, así que un cuerpo armado con esos nombres es uno que admite. `api.content_types()` es el mapa de solo lectura de tipo de contenido a los eventos que puede llevar. Los dos lanzan `PeerMessageError` ante un par que la admisión no tomaría. `api.is_event_id` y `api.EVENT_ID_PATTERN` son la forma del `event_id` de un mensaje (32 hex en minúscula), y `api.is_request_id` y `api.REQUEST_ID_PATTERN` la forma de un id de pedido. Solo verifican la forma: un id es un identificador, nunca un secreto ni una prueba.

`api.received_requests(person)` devuelve los pedidos cuya apertura el dispositivo de esa persona reportó a esta máquina, como tuplas `PeerRequestRef` con `org`, `requester`, `addressee`, `request_id`, `revision` (la revisión válida más alta), `withdrawn` y `subject`. Leé los campos por atributo: la tupla crece al final, así que desempaquetarla en cinco nombres se rompe. `withdrawn` es `True` apenas existe un retiro válido del solicitante, sin importar el orden de las filas, y el pedido sigue en el resultado; como todo acá, es reportado, no probado. `subject` es el token cerrado opcional (letras, dígitos y `._:-`, hasta 128) que una apertura o revisión puede llevar, tomado de la apertura válida más alta, y `None` si falta o si las aperturas válidas de esa revisión no coinciden. Una revisión puede cambiarlo. Un cuerpo con `subject` exige la época de admisión `peer-admission-4`: un receptor con una época anterior lo retiene hasta actualizarse. Es lo que necesita quien envía para dirigir una respuesta, un reply o un done. Solo tokens cerrados: ni título, ni pedido, ni nota, ni evidencia, ni clave del emisor, sobre o hash del cuerpo. Es reportado, no probado: el solicitante es quien el transporte dijo que envió la apertura. Deja afuera un pedido sin apertura válida y uno cuyo destinatario dio dos respuestas distintas a una misma revisión. El registro de pares es de toda la máquina, así que no hay argumento de proyecto. Lanza `ReceivedRequestsError` en un host con alcance de tenant (el registro no tiene aislamiento por tenant), cuando el registro no se puede leer limpio y cuando el pliegue falla, de modo que una tupla vacía siempre significa que no se reportó ningún pedido.

`api.received_request_text(org, requester, request_id, revision, *, act)` devuelve el texto de una apertura recibida como un `ReceivedText` (`org`, `requester`, `request_id`, `revision`, `event`, un mapa `fields` de solo lectura con el título, el pedido, el motivo y el motivo de severidad de esa apertura cuando existen, y `body_sha256`). Es la única salida programática de texto remoto, para un host que debe mostrárselo a una persona. `act` es obligatorio: la referencia propia del host al acto que autoriza la lectura, un token de hasta 128 letras, dígitos y `._:-`. Lo declara el host. daimon no verifica nada sobre él y nunca lo rotula como humano ni como probado. Antes de devolver el texto se escribe de forma durable en el registro de pares un recibo `read` que nombra el acto y el cuerpo guardado; si esa escritura falla, se lanza `ReceivedTextError` con `receipt_failed` y no sale texto. Un rechazo no escribe recibo. El recibo registra la afirmación `declared`. Cuando un acto firmado pueda verificarse con la tabla de verificadores, el mismo argumento `act` lo llevará y los recibos nuevos registrarán el nivel probado, sin cambiar esta firma ni reescribir recibos anteriores; hasta entonces un `act` que empieza con un tipo de verificador y dos puntos se rechaza como `bad_act`. `ReceivedTextError` es un `ReceivedRequestsError` con un `reason` cerrado: `tenant_scoped`, `ledger_unreadable`, `no_such_request`, `no_such_revision`, `forgotten`, `conflict`, `ambiguous`, `bad_act` o `receipt_failed`. Nunca devuelve un resultado vacío. `body_sha256` es el digest del cuerpo guardado, así que dos lecturas se pueden comparar y el recibo nombra lo que se leyó; no se puede recalcular desde `fields`, por eso un host que pasa el texto hace el hash de su propia serialización.

## Hosts que embeben daimon: la superficie git sellada

Un programa que embebe daimon y trabaja en directorios escritos por alguien de
menor confianza elige la postura sellada (`DAIMON_GIT_POSTURE=sealed`, o
`hostgit.configure(posture="sealed", ceiling=...)` antes de la primera lectura
de proyecto) y hace todo su git a través de `daimon_briefing.hostgit`. Estas
llamadas existen solo bajo esa postura, salvo `project`, que responde en ambas.

| Llamada | Qué hace |
|---|---|
| `project(path)` | El checkout al que pertenece `path`, o un código de rechazo. Corre la verificación de forma y la compuerta de la lista de claves de config antes de devolver un checkout. |
| `run(checkout, *args)` | Una llamada a git sobre un checkout que devolvió `project`, de una tabla fija de subcomandos (`diff`, `show`, `log`, `diff-tree`, `diff-index`, `diff-files`, `status`, `init`, `rev-parse`, `ls-files`, `ls-tree`, `cat-file`, `symbolic-ref`, `for-each-ref`, `rev-list`, `add`). La compuerta corre de nuevo en cada llamada. Un checkout rechazado responde con código 125, un cuelgue con 124, y una salida estándar por encima de `max_output` (64 MiB por defecto, `max_output=` para cambiarlo) con 126 y salida vacía, nunca un prefijo. El texto se decodifica como siempre: CRLF pasa a LF y una salida que no decodifica lanza `UnicodeDecodeError`. |
| `run_bytes(checkout, *args)` | La misma llamada, con la misma compuerta, tabla, `timeout`, `max_output` y códigos de salida, que devuelve la salida de git tal como la escribió, en bytes. Nunca lanza `UnicodeDecodeError`. |
| `read_object(checkout, oid, *, max_bytes, kind="blob", timeout=15)` | Los bytes exactos de un objeto, verificados. Una llamada a `cat-file --batch`; `oid` debe ser un id completo en minúsculas (40 o 64 hex) y `kind` uno de `blob`, `commit`, `tree`, `tag`. El tipo y el tamaño salen del encabezado de git para esos mismos bytes, los bytes deben dar el hash `oid`, y la compuerta corre de nuevo cuando git terminó. Lanza `ObjectReadError` y nunca devuelve bytes parciales. |
| `init(path)` | Crea un repositorio con un directorio de plantillas vacío y devuelve `project(path)`. |
| `fetch_local(lead, member, branch, member_name)` | Trae la rama del clon del miembro al lead como `refs/members/<member_name>/<branch>`, solo transporte local, sin tags ni submódulos. Ambos repositorios pasan la compuerta. |
| `declare(root, slug=..., origin_url=...)` | Declara la identidad de un proyecto una vez por proceso. También expuesto como `api.declare_project`. Es un dato: la raíz igual pasa la compuerta. |

`ObjectReadError` es una `Exception` simple (no una `ValueError`, así un
`except ValueError` amplio no puede tragarse un rechazo). Tiene `code`, `oid` (el
id que pasó quien llama) y `refusal` (el `Refused` cuando el código es
`refused`). Su mensaje es el código y el oid, nunca el stderr de git. Los
códigos son `refused`, `not-found`, `wrong-type`, `too-large`, `timeout`,
`mismatch` (el id devuelto, la cantidad de bytes o el hash no coinciden),
`git-failed` y `unavailable`. Un `oid`, `kind`, `max_bytes` o `timeout` mal
formado lanza `ValueError` antes de ejecutar git, y un checkout o una postura
que no sea sealed lanza `TypeError` o `RuntimeError`, igual que `run`. Todo
proceso git sellado además ignora los replace refs y `info/grafts`, así que el
mismo id de objeto siempre da el mismo contenido. Un listado de
`run_bytes("ls-tree", "-z", ...)` es la respuesta de git y no está verificado por
hash; los blobs que nombra se pueden leer con `read_object`.

Códigos de rechazo: `not-a-dir`, `outside-ceiling`, `no-git-below-ceiling`,
`gitfile`, `symlink`, `empty-gitdir`, `commondir`, `unreadable`,
`worktree-config`, `alternates`, `config-unreadable`, `config-key:<section>.<name>` (una
clave de config fuera de la lista permitida, sin la subsección), `checkout-changed`, `init-failed`.

El código `commondir` cubre un `.git/commondir`, que puede apuntar git a otra parte.
Solo pasa un contenido: un archivo regular (no un enlace simbólico) con
exactamente `.` o `.` y un salto de línea, que nombra al propio gitdir. Un host
que ejecuta código no confiable en un sandbox puede poner ese archivo y
montarlo de solo lectura, para que nada dentro del sandbox redirija el
repositorio. `run`, `run_bytes` y `read_object` vuelven a comprobar el control
cuando git termina y no entregan salida si ya no pasa. Un archivo escrito y
borrado mientras git corre no se detecta; eso lo impide el montaje de solo
lectura.

Un rechazo es `hostgit.Refused(reason, config)`. `reason` es el código de arriba y es lo único que compara la igualdad. `config` es la clave que causó el rechazo como `ConfigKey(section, name, subsection)` cuando el código es uno `config-key:`, y `None` en los demás casos, así un host puede ramificar sin parsear texto. `subsection` se completa solo para un nombre de `hostgit.CONFIG_SUBSECTIONS` (hoy `filter.lfs`) y es `None` para cualquier otra subsección, porque una subsección es texto que escribió el repositorio y puede traer una URL con credenciales. `Refused.as_dict()` da la forma JSON `{"code", "config"}`. Un listado que solo falló (`config-unreadable`, por timeout o error al lanzar git) no se recuerda: la próxima llamada vuelve a preguntarle a git.

Las lecturas también rechazan. Una función que lee los datos de un proyecto por una ruta lanza `config.ProjectRefused` cuando SEALED rechazó ese checkout, nunca una respuesta vacía. Un directorio que no es un checkout (`Refused.no_checkout`, los códigos de `hostgit.NO_CHECKOUT_CODES`: `no-git-below-ceiling`, `not-a-dir`) no se rechaza: lee y escribe su propio bucket de ruta literal. `outside-ceiling` sigue siendo un rechazo, porque hostgit no miró ahí. Trae `code`, `config` y `path`. `config.checkout_refusal(path)` devuelve el `Refused` de un directorio, o `None`. Los lectores de biblioteca de `daimon_briefing.api` que reciben una ruta de proyecto (`lookup`, `match`, `why`, `queue`, `listing`, `inbox`, `inbox_listing`, `join`, `ledger_health`, `masked`, `loops`) también la lanzan, igual que los escritores (`write_handoff`, `open_loop`, `block_loop`). Se exportan `api.ProjectRefused` y `api.checkout_refusal`. Un subdirectorio se juzga por el checkout en el que está, y un slug, un `BucketRef` o `None` nunca se rechaza. Los lectores de briefing (`render_briefing`, `preview_briefing`, `briefing_text`) responden con un estado y nombran el rechazo en su nota, y `serializes`, `serialize_rows`, `heal_plan` y `heal_all` siguen abiertos.

La lista permite `branch.<name>.vscode-merge-base`, que VS Code usa como
metadato para seleccionar una rama. Otras claves del editor requieren su propia
revisión.

El briefing del proyecto muestra el motivo de un rechazo de checkout sellado,
incluso cuando todavía no tiene checkpoint. El diagnóstico corresponde al
proyecto y a la respuesta actuales. También aparece en `daimon status`. Las
verificaciones de estado que necesitan Git conservan el motivo de omisión
`git-refused` cuando se rechaza el checkout.

| Host o superficie | Entrega del diagnóstico de rechazo |
|---|---|
| Claude Code, Codex, Gemini CLI | Briefing al iniciar sesión mediante la CLI compartida. |
| Kimi Code | Briefing del primer prompt mediante la CLI compartida. |
| Hermes | Preparación y renderizado compartidos en proceso. |
| API de Python, MCP | Briefing compartido para consumidores automáticos. |
| Windsurf | Briefing por CLI o MCP. La inyección automática del briefing por el hook de captura no está soportada. |

Para mantener las llamadas a git en un solo lugar, el censo se corre sobre el
propio árbol del host desde un test:

```python
from daimon_briefing import testing

testing.assert_single_git_owner(host_module_paths, allowlist)
```

`testing.git_spawn_sites(paths)` devuelve los sitios que encontró, como
`{(módulo, función, primitiva): números de línea}`.
