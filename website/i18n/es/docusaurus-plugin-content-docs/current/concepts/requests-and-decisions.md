---
sidebar_position: 7
description: "Solicitudes entre proyectos, la cola decide, los pendientes abiertos, las enmiendas, y los eventos de log libres: cómo un proyecto le pide algo a otro, y qué sigue esperando una decisión humana."
---

# Solicitudes y decisiones

La memoria de un proyecto no se detiene en su propio límite. Un proyecto le
puede pedir algo a otro, y daimon sigue las dos puntas de ese pedido, más
una cola separada para todo lo demás que está esperando una decisión humana
adentro de un solo proyecto.

## Solicitudes entre proyectos

Una solicitud vive en el bucket propio del proyecto **emisor**: "este
proyecto le pide algo a aquel, y esta es la razón". El destinatario nunca
escribe en el ledger del emisor. Descubre el pedido leyendo el bucket del
emisor al momento del briefing, y lo responde con su propia decisión,
registrada en su propio bucket. Toda solicitud abarca entonces dos buckets,
y la vista combinada que ve cualquiera de las dos partes se arma al momento
de leer; nadie escribe nunca en el ledger de otro proyecto.

Cómo abrir una solicitud, seguirla y responder una está en la [guía para pedirle algo a otro proyecto](../guides/ask-another-project.md).

Hay dos tipos de pedido:

- **`work`**, el default: le pide al destinatario que cambie algo o gaste
  esfuerzo, y espera la decisión de una persona ahí antes de contar como
  aceptado.
- **`info`**: se puede responder con los propios artefactos del
  destinatario. Responder uno expone lo que sabe el proyecto destinatario,
  así que primero decide su lado (ver [Quién decide](#quién-decide) más abajo). Abrir un pedido
  `info` normalmente requiere un canal humano también del lado del emisor. Un agente solo
  puede abrir uno bajo una [regla](./rulings.md) activa de tipo `verb=open`
  que su propio proyecto ratificó para ese destinatario, y el registro lo
  dice claramente, así que un pedido abierto por una regla nunca parece uno
  que abrió una persona a mano.

### Quién decide

**`accept` / `reject` / `needs-info`** son la decisión del destinatario, y son solo para humanos: hace falta una terminal interactiva. La única excepción tallada vale igual para los dos tipos: un agente solo puede aceptar un pedido `info` o `work` cuando una [regla de permiso de solicitud](./rulings.md#los-permisos-de-solicitud-también-son-una-clase-de-regla) activa del proyecto destinatario (`verb=accept`, el `kind` del pedido, `by=agent`) nombra a ese emisor puntual, y el registro entonces también nombra la regla. Vale en todo canal de agente. Sin esa regla el pedido sigue abierto en la cola de decisiones del propio destinatario, y el rechazo al agente nombra al emisor y la regla que una persona ratificaría. Un `done` de un agente sobre un pedido que nadie aceptó es un reclamo que espera a una persona, igual que en `work`, y `reply` necesita un registro aceptado. Los accepts escritos antes de esta regla conservan su estado. `reject` es definitivo para ese registro: el emisor abre una solicitud nueva en vez de volver a pedir.

## `decide`: qué está esperando por vos

`daimon loops` lista los pendientes abiertos y direccionables propios de
este proyecto, la contraparte de lectura de cerrar uno con `resolve`.
`daimon decide` es su espejo del lado humano: todo lo que de verdad está
esperando una persona, cada cosa con el comando exacto que la cierra.

Los comandos están en la [guía de decidir y ratificar](../guides/decide-and-ratify.md).

Lo que entra en esta cola es estructural, no una cuestión de gusto: un
registro pertenece acá solo cuando su propio camino de escritura rechaza un
canal que no sea humano, la misma regla que hace que `request accept`,
`amend ratify`, `ruling ratify` y `refute ratify` sean solo para humanos
desde el vamos. `decide` lee registros que ya existen y no escribe nada, así
que abrirlo nunca cambia lo que ve un agente. Por defecto está acotado a
este proyecto; los demás proyectos llegan solo como conteos, y
`--all-projects` los expande a texto completo, cada comando ya enrutado con
`--slug` para que igual corra desde donde estás. El briefing lleva el mismo
conteo en una sola línea, que apunta de vuelta acá.

## Trabajo debido que espera algo

El trabajo que este proyecto aceptó puede decir de qué espera, y un loop
también. El mismo comando sirve para ambos:

```text
daimon loops block q-81560f0954c7 --blocked-by q-a6c788474f92
daimon loops block q-81560f0954c7 --clear
```

`--blocked-by` toma un id de solicitud que este proyecto conoce, un id de loop vivo o
un id de decisión, y se repite para varios. El objetivo es un loop debido
(`o-...`) o una solicitud que este proyecto aceptó y todavía debe; se rechaza
una solicitud ya hecha, desconocida o enviada por este proyecto, y también un
bloqueo que esperaría a sí mismo (directo o en ciclo). Gana la última
declaración. Es una fila en el ledger propio de este proyecto, la misma que
usa un loop.

Lo bloqueado se deriva al leer, nunca se guarda. `daimon request inbox` y la
herramienta MCP `requests_inbox` agregan `blocked_by` (cada bloqueo con su
tipo y una palabra de estado) y `waiting` a una solicitud que tiene bloqueos;
una solicitud sin ellos conserva exactamente las claves que tenía. El panel de
lo debido del brief la marca `[waiting on q-...]` hasta que todos los bloqueos
se liberan: una solicitud se libera cuando está `done` (aceptada no alcanza),
un loop cuando se cierra, una decisión cuando sale de la cola.

Quien envió la solicitud no puede leer el ledger de este proyecto, así que
cada cambio del conjunto también registra una nota `replied` que nombra los
bloqueos. El remitente la ve en su próximo brief. Repetir el mismo conjunto no
escribe una segunda nota.

Un evento sin id (una firma, un deploy) es un loop: abrí uno con
`daimon loops add`, bloqueá las solicitudes con él y resolvelo cuando el
evento ocurra. Eso libera de una vez a todas las solicitudes que esperan.

Límites: un ciclo que cruza proyectos (A espera a B, B a A) no se detecta,
porque cada proyecto lee solo su propio ledger. Un bloqueo nunca se libera
solo con eventos de otro proyecto; alguien lo resuelve o lo termina acá.
`--blocking` en `request open` no tiene relación: es el remitente diciendo que
no puede seguir hasta que respondas.

## Enmiendas: el estado avanzó, el pendiente sigue abierto

Una enmienda dice que el estado de un ítem del briefing avanzó mientras el
ítem sigue abierto. No es una resolución (el pendiente no se cerró) ni un
reverify (nada se puso viejo): es el verbo para el paso intermedio, con
evidencia, como "se aprobó el issue al que hacía referencia" o "se destrabó
el bloqueo".

`--change` es un conjunto cerrado: `progressed`, `blocked` o `changed`. La
`--evidence` es una cita textual de la transcripción, no un resumen,
verificada byte a byte contra la transcripción de la sesión al final de
ella. La propuesta de un agente queda invisible en el briefing hasta que esa
verificación pasa; una vez que pasa, se renderiza como una línea marcada, sin
confirmar, atribuida al agente, con sus propios comandos de confirmar y
rechazar, nunca como un hecho asentado, porque una verificación aprobada
certifica que la cita existe, no que significa lo que el agente dice que
significa. Solo un `ratify` humano explícito gana el marco neutro de
"amended". Una enmienda rechazada se puede volver a proponer: el rechazo es
un resultado registrado, no un candado sobre la afirmación.

## `log`: un rastro libre

```sh
daimon log --text "…" --kind note
```

`log` agrega un evento libre a la línea de tiempo propia del proyecto. Cero
LLM, nada extraído, nada rankeado: es para la nota que pertenece al
registro pero no es en sí un pendiente, una decisión, ni una afirmación
sobre el estado actual de nada.
