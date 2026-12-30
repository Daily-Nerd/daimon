---
sidebar_position: 7
description: "Cuando no aparece un briefing o falló una captura: leer status, reintentar con heal, qué significa cada sesión salteada, y un ledger que no se puede leer."
---

# Resolución de problemas

Empezá con `daimon status`. Informa la salud de la captura con honestidad, fallas y saltos incluidos: el checkpoint más nuevo del proyecto y su antigüedad, el último resultado de serialize, y una línea por problema con qué hacer.

## Sin briefing, nada capturado

- Una sesión con menos de `DAIMON_MIN_MESSAGES` (10 por defecto) turnos de conversación más llamadas y resultados visibles de herramientas no se serializa a propósito. La línea de salto en `serialize.log` muestra el desglose, por ejemplo `transcript too short (8 turns + 0 tool results = 8 < 10)`, y termina con `[skip=too-short]`. Bajalo con `echo 'DAIMON_MIN_MESSAGES=4' >> ~/.daimon/env` si estás probando con sesiones cortas.
- Comprobá que los hooks estén instalados con `daimon hooks status`, y las skills con `daimon skill status`.
- Comprobá que el backend responde con `daimon configure --test`.

## Una captura falló

El próximo inicio de sesión reintenta una vez, en segundo plano, la sesión fallida más nueva con `daimon heal`. Podés correrlo vos:

```sh
daimon heal --dry-run     # explica qué se repararía, y por qué no
daimon heal               # la falla más reciente
daimon heal --all         # cada sesión reparable de esta máquina
daimon heal --force       # gasta otro intento en una sesión que usó su reintento
```

`--project <dir>` lo limita a un proyecto y `--session <id>` a una sesión. Una sesión que heal saltea se nombra con su razón:

| razón | qué significa |
| --- | --- |
| `retry-exhausted` | el reintento ya corrió y la sesión sigue fallando; volvé a correr con `--force` |
| `unrecoverable` | no hay registro de lanzamiento, así que no se puede reparar |
| `hung` | el serialize arrancó y nunca informó resultado, y no se registró la ruta del transcript |
| `admission-refused` | el ledger de eventos del proyecto no se puede leer (mirá abajo) |
| `repairing` | ya está corriendo una reparación de ese ledger |
| `project-unknown` | un transcript archivado bajo un directorio de proyecto cuyo proyecto no se puede recuperar; corré `daimon serialize <transcript> --project <dir>` |
| `import` | un intento de importación, que heal nunca reintenta; volvé a correr `daimon import` para retomar |

Una falla sigue pendiente hasta que algo la resuelve: un éxito posterior, un skip final, un checkpoint que cubre la sesión, o que su transcript ya no exista. La cantidad de otras sesiones que escribieron en el log nunca termina una falla. Una sesión cuyo archivo de transcript ya no está no tiene nada más que capturar, así que `daimon status` la cuenta aparte (`lost: N (never captured, transcript gone)`), `heal` nunca la lista y la salud la ignora. El conteo se lee del disco cada vez, así que si el transcript vuelve, la sesión vuelve a estar pendiente. Status y heal leen los últimos 4 MB de `serialize.log`; cuando el log es más largo, `daimon status` avisa que las líneas más viejas no se leen.

Una sesión que se lanzó, nunca terminó y no tiene ruta de transcript registrada no tiene ningún hecho que la cierre. Cerrala a mano, desde una terminal:

```sh
daimon heal --dismiss <session-id>
```

Esto escribe la misma línea final de skip que recibe una sesión demasiado corta, con un motivo que dice que una persona la descartó. Heal no la reintenta, aunque su transcript todavía exista; si existe, el comando imprime `daimon serialize <transcript>` para capturarla en su lugar. Es solo para personas (un agente no puede correrlo), va solo, y se niega con una sesión que no está pendiente: desconocida, ya terminada, perdida o en reparación.

## Un ledger no se puede leer

Cuando el `events.jsonl` de un proyecto no se puede leer (un marcador de conflicto, un byte malo, un error del SO), daimon se niega a escribir un checkpoint para él, antes de llamar al modelo, así que el rechazo no cuesta nada. `daimon status` nombra el ledger y la cura, y el próximo briefing dice cuántas sesiones esperan. Repará el ledger y dejá que heal las reintente:

```sh
daimon ledger repair events --dry-run
daimon ledger repair events
```

`ledger repair` reúne las filas partidas en varias líneas y mueve cada línea que no puede parsear a `<name>.quarantined-lines` junto al ledger. Un rechazo solo se pierde cuando su transcript ya no está.

## Las líneas `handsal:` en status

En macOS, cuando [handsal](https://github.com/Daily-Nerd/handsal) está instalado, `daimon status` dice si esta máquina está enrolada, con una línea por cada organización fijada aquí:

```text
handsal: org CTZv bxN0 ITdu enrolled
handsal: org BNLT tRnr nGfL not set up (local_key_unknown)
```

La línea es información. Nunca prueba que una persona haya aprobado algo.

Una máquina sin handsal no imprime nada. `daimon status --json` y la herramienta MCP `daimon_status` siempre llevan una lista `machine`, nunca vacía, de `{org, status, reason}`:

| `status` | significado |
| --- | --- |
| `enrolled` | handsal dice que la llave de esta máquina está enrolada en la organización |
| `not_set_up` | aquí todavía no hay nada configurado: sin verificador, sin pin, sin llave, o la organización no agregó esta llave |
| `stale` | la vista local de la organización está desactualizada |
| `broken` | la verificación falló o encontró daño; `reason` dice cuál |
| `withheld` | `DAIMON_TENANT_SCOPED` está activo, así que nada se ejecutó y no se nombra ninguna organización |

`org` es el id de la organización tal como lo escribe handsal (47 caracteres que empiezan con `uEi`), o `null` cuando la fila habla de la máquina entera. La línea impresa usa la misma forma corta que un aviso de handsal: los 12 caracteres que siguen a `uEi`, en grupos de cuatro. `reason` es un código de handsal, o uno de daimon: `tenant_scope`, `unsupported_platform`, `binary_missing`, `start_failed`, `timeout`, `nonzero_exit`, `unparseable_output`, `not_an_object`, `no_reason`, `malformed_answer`, `unreadable_reason`, `internal_error`. Pueden aparecer códigos nuevos en cualquier versión, así que muestra `reason` como texto y decide solo con `status`.

- `broken (unsupported_command)`: el handsal instalado es anterior a v0.8.0. Actualízalo.
- `broken (timeout)`: status espera a handsal como máximo 5 segundos en total.
- Un solo pin dañado hace que handsal rechace la lista entera, así que no se muestra ninguna organización hasta arreglarlo.

daimon solo ejecuta el verificador en `/Library/Application Support/handsal/bin/handsal-check`. No se guarda nada. Windows y Linux no se leen.

## Una línea `legacy:` en status

Existe un bucket escrito antes de la 0.42.0 para este proyecto. `daimon bucket migrate` lo mueve: mirá [Actualizar daimon](./upgrade.md#actualizar-a-través-de-la-0420).
