---
sidebar_position: 1
description: "Instala daimon y obtene tu primer briefing en seis pasos, desde uv tool install hasta un checkpoint que la proxima sesion realmente lee."
---

# Inicio rápido

De la instalación a tu primer briefing. Seis pasos, dos opcionales.

## 1. Instala el CLI

```sh
uv tool install 'daimon-briefing[pretty]'
```

`pipx install 'daimon-briefing[pretty]'` funciona igual. El extra `[pretty]`
agrega tablas y paneles enriquecidos a `status` y `brief`; sin él, la salida
es texto plano.

## 2. Conecta un LLM

La serialización — convertir una sesión terminada en un checkpoint — necesita
un endpoint de LLM. Ejecuta:

```sh
daimon configure
```

Si el CLI `claude` está en tu PATH, esto imprime `✓ ready` y ya está — cero
configuración. Si no, apunta daimon a cualquier endpoint compatible con
OpenAI:

```sh
daimon configure --backend litellm \
  --base-url https://generativelanguage.googleapis.com/v1beta/openai \
  --api-key <TU-KEY> --model gemini-2.5-flash
```

Después verifica el backend de punta a punta antes de confiar en él:

```sh
daimon configure --test
```

Esto envía un prompt mínimo por el backend resuelto y reporta si pasó o
falló. La configuración se escribe en `~/.daimon/env` — mira
[Configuración](../reference/configuration.md) para todas las variables, y la
[matriz de backends](../reference/backends-tested) para combinaciones de
modelos medidas en uso real.

## 3. Conecta tu host

Los hooks son lo que captura tus sesiones. Para Claude Code, instala el
plugin — registra los hooks de sesión por sí solo:

```
/plugin marketplace add Daily-Nerd/daimon
/plugin install daimon@daimon
```

Para Windsurf, Codex o Gemini CLI, sigue la página de tu host en
[Hosts](../hosts/) — cada host expone una superficie de hooks
distinta, y las guías por host cubren los pasos exactos de registro y sus
particularidades.

## 4. Llena el briefing con sesiones pasadas

Opcional, y vale la pena en una instalación nueva: los transcripts que ya están en esta máquina pueden llenar el briefing antes de que termine tu primera sesión en vivo. Corrélo desde el directorio del proyecto, con el backend del paso 2 ya configurado:

```sh
daimon import --project . --plan   # imprime el plan y su costo, no gasta nada
daimon import --project .          # lo ejecuta
```

La [guía de importación](../guides/import-past-sessions.md) explica el plan, el costo, cómo retomar una corrida detenida y qué dice el primer briefing.

## 5. Enséñale el protocolo a tu agente (opcional, recomendado)

Los hooks capturan sesiones; la skill le enseña al agente del otro lado cómo
*usar* el briefing — leerlo al inicio de sesión, tratar los ítems `verbatim`
como citas inmutables, verificar afirmaciones que parezcan desactualizadas
antes de repetirlas:

```sh
daimon skill install claude
```

`daimon skill list` muestra los destinos de instalación para otros hosts. Corré `daimon skill install` sin host para que daimon detecte qué corre esta máquina, o `daimon skill install --all` para cablear todos los hosts que encuentre sin preguntarte.


## 6. Termina una sesión, inicia la siguiente

Ese es todo el ciclo:

1. Trabaja una sesión normal en tu agente.
2. Termínala. El hook de fin de sesión serializa un checkpoint en segundo
   plano.
3. Inicia la siguiente sesión. El briefing se inyecta al arrancar:

```
While you were away, here's where we left off.

Decisions made:
- [✓ verbatim] Postgres advisory locks over Redis locks for the scheduler: "let's not add a Redis dependency for this"
- [~ inferred] Feature-flag the new invoice path; default off until QA signs off

VERIFY BEFORE TRUSTING (state may have changed outside this session):
- [✓ verbatim] PR #212 state (you said you'd merge it yourself from the UI): "I'll merge it after the demo" [o-5a1c03]

Open loops:
- [✓ verbatim] Retry policy for the payments webhook (exponential or fixed?): "don't ship the retry loop until we pick a policy" [o-5a1c04]
- [~ inferred] The staging config drift needs an owner [carried] [≈ corroborated ×2] [o-5a1c05]
```

`[✓ verbatim]` significa que un verificador determinista encontró esa cita
en la transcripción de la sesión; `[~ inferred]` marca las conclusiones
propias del modelo. El sistema de etiquetas es el punto del producto — mira
[Clases de confianza](../concepts/trust-classes.md).

También puedes leerlo en una terminal en cualquier momento con
`daimon brief`.

:::note[Las sesiones cortas se omiten a propósito]
Una sesión con menos de `DAIMON_MIN_MESSAGES` (por defecto: 10) turnos de
texto más resultados de herramientas no se serializa — no hay nada que valga
la pena recordar en un intercambio de dos mensajes. Si estás evaluando daimon y quieres capturar tus sesiones
cortas de prueba, baja el umbral por ahora:

```sh
echo 'DAIMON_MIN_MESSAGES=4' >> ~/.daimon/env
```
:::

## Confirma que funciona

```sh
daimon status
```

Status reporta la salud de captura con honestidad — fallas, omisiones y
crashes incluidos. Las líneas que importan en una instalación fresca:

```
project checkpoint: <session id>, written <n>m ago
last serialize result: success — wrote checkpoint: ...
```

Si la última serialización falló, el siguiente inicio de sesión la reintenta
una vez en segundo plano: lanza `daimon heal`, que re-serializa la sesión
fallida más reciente cuya transcripción sigue en disco. Un solo reintento
automático por sesión. Ejecuta `daimon heal` para reintentar ahora, `daimon
heal --all` para cada sesión reparable de esta máquina (`--project <dir>`
para un solo proyecto), o `daimon heal --force` para gastar otro intento en
una sesión que ya usó su reintento (`--session <id>` para elegir una).

## Antes de terminar una sesión

Si dejás trabajo sin terminar, pasá el batón — una línea imperativa que la
próxima sesión ve arriba de todo en su briefing:

```sh
daimon handoff "Terminá la migración primero. Ojo: la DB de staging está vieja."
```

Un checkpoint reconstruye lo que pasó; el batón lleva lo que pensabas hacer
después. Historia completa en [el ciclo de vida](../concepts/lifecycle.md).

## Adónde seguir

- [Referencia CLI](../reference/cli/index.md) — todos los verbos, una página.
- [Configuración](../reference/configuration.md) — todas las variables de entorno,
  incluido el interruptor de apagado `DAIMON_DISABLE`.
- [Hosts](../hosts/) — detalle de configuración por host y
  limitaciones conocidas.
- [Memoria de equipo](../team/) — comparte checkpoints con tu equipo
  a través de un remoto git privado (opt-in).
