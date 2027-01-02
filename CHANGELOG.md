# Changelog

All notable changes to daimon are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.101.1](https://github.com/Daily-Nerd/daimon/compare/v0.101.0...v0.101.1) (2027-01-02)


### Performance Improvements

* **jsonl:** parse each request and ruling ledger once per pass ([fa1faa7](https://github.com/Daily-Nerd/daimon/commit/fa1faa7131e14e4cf74e0fdddf9f8d6778d97534))
* **view:** mask only the asked items on a lookup ([41de99f](https://github.com/Daily-Nerd/daimon/commit/41de99fa913aa7520d8f747ed05a7c94e7191109))

## [0.101.0](https://github.com/Daily-Nerd/daimon/compare/v0.100.1...v0.101.0) (2026-12-30)


### Features

* record the host versions that wrote a session ([1e4758c](https://github.com/Daily-Nerd/daimon/commit/1e4758cfc826568cbfa6bafcf75749923a848ca3))


### Code Refactoring

* **heal:** plan the single heal where the plans live ([f598a56](https://github.com/Daily-Nerd/daimon/commit/f598a56e276b40ca0061cebdd34aad7c556fcbc8))
* **serialize:** move heal and liveness into serialize/ ([2a8566f](https://github.com/Daily-Nerd/daimon/commit/2a8566f1c40102a820e5e0d2cd5423646b5bf9ee))
* **serialize:** move quote verification and grounding into serialize/ ([468f52a](https://github.com/Daily-Nerd/daimon/commit/468f52ab01a09d1f414b4f205df9c92a191f4c28))

## [0.100.1](https://github.com/Daily-Nerd/daimon/compare/v0.100.0...v0.100.1) (2026-12-30)


### Bug Fixes

* **bucket:** treat a root that cannot be looked at as possibly alive ([5919c78](https://github.com/Daily-Nerd/daimon/commit/5919c7859b36891bcbbec1699c83b0dac97c232f))
* **health:** say cannot look where a locked path read as gone ([e09549c](https://github.com/Daily-Nerd/daimon/commit/e09549c7717ec4545e620c4bd59795b27e7bf493))
* **privacy:** report a forget or audit that could not look as incomplete ([4cf791c](https://github.com/Daily-Nerd/daimon/commit/4cf791cd80a8ba8a39718b7201a19ff3c135f828))


### Code Refactoring

* **serialize:** move the pipeline parts into serialize/ ([3e1789c](https://github.com/Daily-Nerd/daimon/commit/3e1789cff8c753f419975ba90edabd885cd397f0))

## [0.100.0](https://github.com/Daily-Nerd/daimon/compare/v0.99.0...v0.100.0) (2026-12-30)


### Features

* **status:** show the handsal machine status per organization ([52de7fa](https://github.com/Daily-Nerd/daimon/commit/52de7fad667386b2a0a7426b09944f4c023c450b), [bf5f856](https://github.com/Daily-Nerd/daimon/commit/bf5f856af55f1c4ee210b64ee2cfd1ef8ac923f0))


### Code Refactoring

* **serialize:** move the llm client into serialize/llm.py ([ae1ce65](https://github.com/Daily-Nerd/daimon/commit/ae1ce65c006a2c741fc217b8f064d3739dd30538))

## [0.99.0](https://github.com/Daily-Nerd/daimon/compare/v0.98.0...v0.99.0) (2026-12-30)


### Features

* **api:** count ruling check firings past the firing log cap ([4ae0960](https://github.com/Daily-Nerd/daimon/commit/4ae0960d374562317494106915d7643849a45baf))
* **api:** recall_by_session says how recall served each session ([51e7f53](https://github.com/Daily-Nerd/daimon/commit/51e7f533a93171806ce14a8bfd80f788092081ee))
* **authority:** read the handsal v0.8.0 reason codes ([b68c4bf](https://github.com/Daily-Nerd/daimon/commit/b68c4bf441ea2e282a6a184099f35c0c5015fa93))


### Bug Fixes

* **hostgit:** accept a commondir that names its own gitdir ([a270045](https://github.com/Daily-Nerd/daimon/commit/a2700455fe1c8d692bd9dd8db5d6d8218ebf09a0))


### Documentation

* **api:** say how a host calls host_preset ([87f9c1b](https://github.com/Daily-Nerd/daimon/commit/87f9c1bc5fbe9b79e396e8cb8109692af7456ad2))
* **hosts:** say that the Gemini hooks need a source checkout ([1a510f5](https://github.com/Daily-Nerd/daimon/commit/1a510f513ab9c6381b2a5866de9f4d078cf37945))


### Code Refactoring

* **briefing:** move the panels into briefing/panels.py ([9437e10](https://github.com/Daily-Nerd/daimon/commit/9437e10f9f878eae5eac08062ba0739f45f5f4b7))

## [0.98.0](https://github.com/Daily-Nerd/daimon/compare/v0.97.0...v0.98.0) (2026-12-29)


### Features

* **api:** host_preset and the host-preset cause ([3082015](https://github.com/Daily-Nerd/daimon/commit/30820153f05467eb3085b077f0a6e5e860cfcd49))
* **checks:** keep a counter of the firings the log cap trims away ([98e733a](https://github.com/Daily-Nerd/daimon/commit/98e733a7757142b6fcd18ed2d81b422a12290cbc))
* **config:** host mode settings source ([5ba7ec7](https://github.com/Daily-Nerd/daimon/commit/5ba7ec78675fe726096ee483051899f76c13f0f9))
* **docs:** generate the host capability matrix from the host table ([7c7a347](https://github.com/Daily-Nerd/daimon/commit/7c7a3478dd8239d6c48588dd367d308d5313a54c))
* **hosts:** one capability table for every host ([56fe2ab](https://github.com/Daily-Nerd/daimon/commit/56fe2abe571dbe2682b9a908e753ca4d926bef14))
* **llm:** host plan, sink checks and refusal ([d232894](https://github.com/Daily-Nerd/daimon/commit/d232894923c0521b5c745c516c90e15c482cfc50))
* **recall:** age-bound the recall delivery log in its writer ([6540fe1](https://github.com/Daily-Nerd/daimon/commit/6540fe1cdb87ef587cd3f9b45bd10d0e213bdda6))


### Bug Fixes

* **jsonl:** name every staged temp file per call, not per process ([b086aa7](https://github.com/Daily-Nerd/daimon/commit/b086aa7578e2ccd29afb6894df48b68cd4951905))


### Documentation

* **hosts:** host mode for the command presets ([c650b3c](https://github.com/Daily-Nerd/daimon/commit/c650b3cd8f3683934f094202789444015e29ec4b))
* **hosts:** keep the host guide pointer a short stub ([133dcc2](https://github.com/Daily-Nerd/daimon/commit/133dcc2d0da52f1fd001a39f9e018040c55116b6))
* **stats:** say where the recall delivery log starts ([fc86e9d](https://github.com/Daily-Nerd/daimon/commit/fc86e9d7b005e930e8d9323af53ebf15d72a622b))


### Code Refactoring

* **briefing:** make briefing a package with the same import path ([48e210e](https://github.com/Daily-Nerd/daimon/commit/48e210e7808139fd55fa530d06d7970b2312cbea))
* **briefing:** move the rulings read into briefing/rulings.py ([91b128a](https://github.com/Daily-Nerd/daimon/commit/91b128ad60efe1d98534ba1fa196e40fabfdcfeb))
* **checks:** record which check intents were measured per host ([efbd7da](https://github.com/Daily-Nerd/daimon/commit/efbd7dad3f5d7979b320f7132fcefc8adadc4d3e))
* **hosts:** read the import column from the importer capabilities ([2ee3694](https://github.com/Daily-Nerd/daimon/commit/2ee36940bfe5d243853ed22281c97abd6fc256f0))

## [0.97.0](https://github.com/Daily-Nerd/daimon/compare/v0.96.4...v0.97.0) (2026-12-20)


### Features

* **recall:** record the live session's project on every recall delivery row ([58eb274](https://github.com/Daily-Nerd/daimon/commit/58eb274a1ffce9a4a14cd8edba1d81ee416b7869)), closes [#1625](https://github.com/Daily-Nerd/daimon/issues/1625)


### Code Refactoring

* let schema own the checkpoint format stamp so the store stops importing the serializer ([afd7eab](https://github.com/Daily-Nerd/daimon/commit/afd7eab1b1bd0113287b12e660e1b65be280bd0e)), closes [#1587](https://github.com/Daily-Nerd/daimon/issues/1587)

## [0.96.4](https://github.com/Daily-Nerd/daimon/compare/v0.96.3...v0.96.4) (2026-12-20)


### Bug Fixes

* do not read a planned file or branch change as a state claim ([e909ac9](https://github.com/Daily-Nerd/daimon/commit/e909ac9673603c2d76fb276fa341d296620abd15))
* read a file or branch claim only when its state word is about it ([18f376b](https://github.com/Daily-Nerd/daimon/commit/18f376bc13fa09361328d6e9124c356e0dce4e95))
* read a PR or issue state claim only when its state word is about the ref ([60cb8ca](https://github.com/Daily-Nerd/daimon/commit/60cb8caccb3214b7315dcd8593253086fbbb74bd))


### Documentation

* say what counts as a file or branch claim in worldcheck ([5d64368](https://github.com/Daily-Nerd/daimon/commit/5d6436842b52706cf983e2de1019071bd0219796))
* worldcheck PR claims follow the same binding rule ([93004ba](https://github.com/Daily-Nerd/daimon/commit/93004ba197017fe7c411805d6e3a7f52f54a0e13))


### Code Refactoring

* keep only the chunk cache storage in the store package ([66e6295](https://github.com/Daily-Nerd/daimon/commit/66e62959e7eb17b4cc7e2a0a5ecbab4a6d00a33d)), closes [#1587](https://github.com/Daily-Nerd/daimon/issues/1587)

## [0.96.3](https://github.com/Daily-Nerd/daimon/compare/v0.96.2...v0.96.3) (2026-12-19)


### Bug Fixes

* **checks:** keep a retired inherited ruling and its firings in the check readers ([986a93a](https://github.com/Daily-Nerd/daimon/commit/986a93ab9caac9b1429570773ddbeffc36f3cee6))
* **verdicts:** an ignored verdict row leaves the record's update time and order alone ([237fd3e](https://github.com/Daily-Nerd/daimon/commit/237fd3ee958ea8d20c496797e1390f9729ecfecf))
* **verdicts:** count a human verdict row once, and only when it lands ([772a009](https://github.com/Daily-Nerd/daimon/commit/772a0094143cf718d7d379effbda4845787b67f8))

## [0.96.2](https://github.com/Daily-Nerd/daimon/compare/v0.96.1...v0.96.2) (2026-12-19)


### Bug Fixes

* **refutations:** decide ratify, overturn and retire in the fold, and let a caller pin them to the version it saw ([9f959c5](https://github.com/Daily-Nerd/daimon/commit/9f959c5ad98f45d0addcdf3f727d5a33c4434183))
* **refutations:** let a human revision that activates be pinned to the version it saw ([f6c4ef5](https://github.com/Daily-Nerd/daimon/commit/f6c4ef5e3eb392d314d4c44821b7cb4ec198c4f7))
* **relations:** decide a human verdict in the fold, and let a caller pin it to the version it saw ([dac7ea0](https://github.com/Daily-Nerd/daimon/commit/dac7ea0d4a8796c64d4bd1254f7fa8de1c57a119))
* **trust:** decide a human verdict in the fold, and let a caller pin it to the version it saw ([e0e8919](https://github.com/Daily-Nerd/daimon/commit/e0e89196341ad472776ae928df8203eb122ff674))
* **trust:** let a human reopening of a dismissed or released quarantine be pinned ([5134767](https://github.com/Daily-Nerd/daimon/commit/5134767dccdc758f172819cf6b8a29b07e99ad5b))


### Documentation

* **python-api:** the version pin and typed errors on relations, trust and refutations ([b8959b8](https://github.com/Daily-Nerd/daimon/commit/b8959b8aa0f58890e38509cc637fac77783b0027))
* **python-api:** the version pin on revise and on reopening a quarantine ([ac70286](https://github.com/Daily-Nerd/daimon/commit/ac70286d65cf0ab27caea3c15563cf3c1c4a52e3))


### Code Refactoring

* **verdicts:** lift the verdict pin, row_effects and typed errors out of amendments ([f9d3d48](https://github.com/Daily-Nerd/daimon/commit/f9d3d48d566d1918d4abdd03d1ae917bedffc2be))

## [0.96.1](https://github.com/Daily-Nerd/daimon/compare/v0.96.0...v0.96.1) (2026-12-19)


### Bug Fixes

* **amendments:** refuse a stale or closed amendment decision, in the fold and before the write ([448e303](https://github.com/Daily-Nerd/daimon/commit/448e303be1806da836bc7e2832c88b1a15c7fd2f))
* **serialize:** run the model CLI with no tools, no user settings and its own temp dir ([0198b7e](https://github.com/Daily-Nerd/daimon/commit/0198b7e84055bcf8579338038aff50cd05dffda6))


### Documentation

* **changelog:** drop the hand-written Unreleased block ([5c9269e](https://github.com/Daily-Nerd/daimon/commit/5c9269e8dc0afd625767e06ee748e5f9ca65729f))


### Code Refactoring

* **render:** move the status renderers into render.status ([bda7eaa](https://github.com/Daily-Nerd/daimon/commit/bda7eaa88f19ec615d667681ac4cc3f1b6b6bd48))
* **render:** move the verb renderers into render.verbs ([afa3d0a](https://github.com/Daily-Nerd/daimon/commit/afa3d0a04693b4ed05324c497ea58d5099ce6a94))
* **store:** make store a package with the same import path ([81a60af](https://github.com/Daily-Nerd/daimon/commit/81a60affcbc15e525a9dc6f792f2d4fba471b260))

## [0.96.0](https://github.com/Daily-Nerd/daimon/compare/v0.95.0...v0.96.0) (2026-12-18)


### Features

* **api:** publish ruling check outcomes per ruling and host ([0a4422f](https://github.com/Daily-Nerd/daimon/commit/0a4422f1ac4824d15aa9eb49e38130b8b54f5b44))
* **serialize:** accept an Anthropic API key by descriptor on claude-cli ([1b2c58d](https://github.com/Daily-Nerd/daimon/commit/1b2c58d789a16eed63f8b68e7db7b6761818280e))


### Bug Fixes

* **checks:** report an unreadable ruling ledger instead of counting nothing ([965d097](https://github.com/Daily-Nerd/daimon/commit/965d0971aaff46fbcbc2b687bb931ef2efa5353d))
* **serialize:** read credential channels from a pure module ([580ac16](https://github.com/Daily-Nerd/daimon/commit/580ac169f1a80eb55aade5b483b82616bbe30262))


### Documentation

* **api:** state which module paths are import-stable ([2aafbc4](https://github.com/Daily-Nerd/daimon/commit/2aafbc44596813e2150cae6b67920b3175f03f30)), refs [#1587](https://github.com/Daily-Nerd/daimon/issues/1587)


### Code Refactoring

* **hosts:** give skill targets their own module so detection stops importing install ([071e8c9](https://github.com/Daily-Nerd/daimon/commit/071e8c939ec549aa8a04768c637dce6430bd25cc))
* **hosts:** move the host config writers into a hosts package ([3419be9](https://github.com/Daily-Nerd/daimon/commit/3419be90fb0bb343f8989a4bcde3ab7b99f1e453))
* **mcp:** move the MCP server and tool handlers into an mcp package ([ca23d7d](https://github.com/Daily-Nerd/daimon/commit/ca23d7d754581e33a344e48fcafd2dfc0471df00))
* **render:** move render and render_stats into a render package ([328e8c5](https://github.com/Daily-Nerd/daimon/commit/328e8c5c9bc013090c472d903752bb8a29702e7e))
* **transcript:** move the shell command classifier to shell_classify ([3dd60e5](https://github.com/Daily-Nerd/daimon/commit/3dd60e566ba31d082f01b5dd2b3d760385d2b8df))

## [0.95.0](https://github.com/Daily-Nerd/daimon/compare/v0.94.0...v0.95.0) (2026-12-17)


### Features

* **serialize:** accept model credentials via DAIMON_CREDENTIAL_FD and DAIMON_CREDENTIAL_NAME ([a86d193](https://github.com/Daily-Nerd/daimon/commit/a86d193665ce598384f686bb735103006e0b192c))
* **transcript:** expose tool call names across host adapters ([47bbb61](https://github.com/Daily-Nerd/daimon/commit/47bbb6103fa5b4fca3fa936f654942651fc11f7b)), closes [#1500](https://github.com/Daily-Nerd/daimon/issues/1500)


### Bug Fixes

* **serialize:** validate credential ownership and backend delivery boundaries ([be15b1e](https://github.com/Daily-Nerd/daimon/commit/be15b1e8fe5c5f80a83f517e4b2eced84d65b029))
* **transcript:** classify every host's shell commands with one scanner ([e332d20](https://github.com/Daily-Nerd/daimon/commit/e332d203f97a60d4f038de6aedb4fe041c8acbb6))
* **transcript:** classify uv tool runs, python clusters and unsplittable commands ([b81d5b1](https://github.com/Daily-Nerd/daimon/commit/b81d5b1456e919aa87f109f85e6074e29a0fc694))
* **transcript:** honour backslash and ANSI-C quoting in comment stripping ([49b2fef](https://github.com/Daily-Nerd/daimon/commit/49b2feff7466d08410df151d560a40b244c0e00f))
* **transcript:** keep Claude exclusion rules scoped to its adapter ([230917a](https://github.com/Daily-Nerd/daimon/commit/230917a1b1a1154934792bdc6a25ecd8d9342bf9))
* **transcript:** preserve provenance across wrapped calls and repeated results ([93e2554](https://github.com/Daily-Nerd/daimon/commit/93e255483bc763606fa5b2f33243218f78437d60)), closes [#1500](https://github.com/Daily-Nerd/daimon/issues/1500)
* **transcript:** read uv global options and keep python inline code as data ([6e749ac](https://github.com/Daily-Nerd/daimon/commit/6e749ac50bcfd9020d7609e5971985a1e6a4fcb4))
* **transcript:** strip shell comments like bash and normalize program words ([576c509](https://github.com/Daily-Nerd/daimon/commit/576c5095e2b0d21aac6c07ee08784407d1405116))
* **transcript:** unwrap codex wrappers as argv and close parallel and opaque call ids ([317814e](https://github.com/Daily-Nerd/daimon/commit/317814e7b6795e30a371ac0e1b9beba338183741))


### Documentation

* **scar:** record the shared classifier and the opaque-command rule ([2df2823](https://github.com/Daily-Nerd/daimon/commit/2df2823cb1afd3f607543e51ba3ca8dd8189f5ff))


### Code Refactoring

* **render:** move the stats renderers into render_stats ([477cc1b](https://github.com/Daily-Nerd/daimon/commit/477cc1b76966e1a9385bf2a00d0c4deda5807a03))

## [0.94.0](https://github.com/Daily-Nerd/daimon/compare/v0.93.1...v0.94.0) (2026-12-16)


### Features

* **decide:** amendment cards show the full loop text ([2f51c83](https://github.com/Daily-Nerd/daimon/commit/2f51c833518e90583038324b9512f2ef8fc6e67a))
* **pending:** amendment rows carry the full loop text in detail ([c499e6c](https://github.com/Daily-Nerd/daimon/commit/c499e6ca44277f44673e3fa6a89209fcbc57f38b))

## [0.93.1](https://github.com/Daily-Nerd/daimon/compare/v0.93.0...v0.93.1) (2026-12-14)


### Bug Fixes

* **buckets:** a merge whose bucket was folded away mid-check refuses instead of crashing ([f53a406](https://github.com/Daily-Nerd/daimon/commit/f53a4068f73be9d875af6c839726c373b4f7f2fd))
* **identity:** know a new project at session start and say why a write did not land ([b3ed0f7](https://github.com/Daily-Nerd/daimon/commit/b3ed0f7a2a7e6a2c15632109d6c01a3e1c2c1d8f))
* **identity:** register the project without delaying session start, and name why resolve, reverify and loops did not write ([df57cad](https://github.com/Daily-Nerd/daimon/commit/df57cadf3eb43ee845f753e961dacacbce6f7ced))
* **llm:** a command that names no model reports it as unspecified, not the model setting ([0e56885](https://github.com/Daily-Nerd/daimon/commit/0e5688519268ecb880fac5e70f8fac1f29de7cad))
* **requests:** tie done verification to the completion it checked and refuse a second done ([6b31474](https://github.com/Daily-Nerd/daimon/commit/6b31474e47ae3e819d7790bf2c234b5f0344e446))
* **serializer:** one resolver for the serializing model, so the chunk cache and the checkpoint label follow the command's own --model ([7ca1393](https://github.com/Daily-Nerd/daimon/commit/7ca13933ed74ac9d62f2bd9cea64353a543096d4))


### Documentation

* **requests:** say a done request takes no second done and the byte-check is per completion ([2913190](https://github.com/Daily-Nerd/daimon/commit/2913190c81b6356a758692139c39301cbc7a12c4))
* **scars:** a check before the bucket locks must tolerate a vanished bucket ([849cb6a](https://github.com/Daily-Nerd/daimon/commit/849cb6a673e0a626ff6c79b927891bab8f9f5b7c))


### Code Refactoring

* **cli:** delete the removed team memory stubs and the status team line ([1bfe6fd](https://github.com/Daily-Nerd/daimon/commit/1bfe6fd21bc632599357638aaa2ebc56e483e01f)), closes [#1549](https://github.com/Daily-Nerd/daimon/issues/1549)

## [0.93.0](https://github.com/Daily-Nerd/daimon/compare/v0.92.0...v0.93.0) (2026-12-12)


### Features

* **loops:** a blocker note tells the requester what the loop is ([d745e0d](https://github.com/Daily-Nerd/daimon/commit/d745e0d9e9fe4c9eaa91a4297de88801f3b10cc0)), closes [#1555](https://github.com/Daily-Nerd/daimon/issues/1555)

## [0.92.0](https://github.com/Daily-Nerd/daimon/compare/v0.91.1...v0.92.0) (2026-12-12)


### Features

* **hostgit:** capture sealed output as bytes with a size bound ([b82d374](https://github.com/Daily-Nerd/daimon/commit/b82d374f3877fa562628710068c95a70327e062e))
* **hostgit:** verified object reads under SEALED ([7c79939](https://github.com/Daily-Nerd/daimon/commit/7c799399ff8598b437e8c0077dca668f12aef5fb))
* **llm:** add explicit opt-in gemini-api HTTP preset and pre-versioned OpenAI URL routing ([e98d879](https://github.com/Daily-Nerd/daimon/commit/e98d87918c1a5fd7c39e11a3b1fe25fbbb9558f1))


### Bug Fixes

* **hostgit:** sealed git ignores replace refs and grafts ([304e2e9](https://github.com/Daily-Nerd/daimon/commit/304e2e9b78e0cf31232c112954f17c0cb94fbf24))


### Documentation

* document run_bytes, read_object and the output codes ([0bb52e2](https://github.com/Daily-Nerd/daimon/commit/0bb52e217d5ad19feb2aa3d9fd815c98ca7e1301)), closes [#1551](https://github.com/Daily-Nerd/daimon/issues/1551)

## [0.91.1](https://github.com/Daily-Nerd/daimon/compare/v0.91.0...v0.91.1) (2026-12-11)


### Documentation

* say team memory was removed and drop the team setup pages ([fa6ee84](https://github.com/Daily-Nerd/daimon/commit/fa6ee8481250b683f6d5b09be7a96e327bb4737b)), closes [#1544](https://github.com/Daily-Nerd/daimon/issues/1544)
* say the old team directory is no longer read ([20fc52f](https://github.com/Daily-Nerd/daimon/commit/20fc52f36cf45c26e386f1b35a9d36327ba091f9)), closes [#1544](https://github.com/Daily-Nerd/daimon/issues/1544)

## [0.91.0](https://github.com/Daily-Nerd/daimon/compare/v0.90.0...v0.91.0) (2026-12-10)


### Features

* add Google Antigravity host adapter ([f5ad513](https://github.com/Daily-Nerd/daimon/commit/f5ad513665f2592bc1506e4b57a6c7be1fef5ee1))
* **cli:** add --expected-version to the request verdict verbs ([32d13f4](https://github.com/Daily-Nerd/daimon/commit/32d13f4a060617bc5279c64e21110a787a179e1b)), closes [#1542](https://github.com/Daily-Nerd/daimon/issues/1542)
* **requests:** pin a verdict to the version of the request the person saw ([52cd46d](https://github.com/Daily-Nerd/daimon/commit/52cd46d2b6dc90c74802c227b17afe8a5338fd75)), closes [#1542](https://github.com/Daily-Nerd/daimon/issues/1542)


### Bug Fixes

* return the receipt-probe counts from the world check instead of module state ([efdd650](https://github.com/Daily-Nerd/daimon/commit/efdd650071f08b7b7810aebb2c5c699138dd3b0b)), closes [#1536](https://github.com/Daily-Nerd/daimon/issues/1536)
* sweep only Antigravity sessions attributed to the current project ([43b6b4b](https://github.com/Daily-Nerd/daimon/commit/43b6b4b2195d83a2d2e7522ffcc4923af12271f8))

## [0.90.0](https://github.com/Daily-Nerd/daimon/compare/v0.89.1...v0.90.0) (2026-12-09)


### Features

* received_request_text gives a host the prose of one opening behind a declared act and a durable read receipt ([200f56f](https://github.com/Daily-Nerd/daimon/commit/200f56f53a9fb694787908a02d88517624f478c1)), closes [#1526](https://github.com/Daily-Nerd/daimon/issues/1526)
* received_requests reports withdrawn and subject, admission epoch peer-admission-4 ([6469261](https://github.com/Daily-Nerd/daimon/commit/6469261e33b8d79d39d4364fd69732abb265e49a)), closes [#1529](https://github.com/Daily-Nerd/daimon/issues/1529)


### Bug Fixes

* the CLI grants a read outside the own project only to a terminal or the host ([7a0534f](https://github.com/Daily-Nerd/daimon/commit/7a0534f80175ff9caf00af0e15cfeb3858d2f824)), closes [#1531](https://github.com/Daily-Nerd/daimon/issues/1531)

## [0.89.1](https://github.com/Daily-Nerd/daimon/compare/v0.89.0...v0.89.1) (2026-12-09)


### Bug Fixes

* a directory that is not a git checkout reads and writes its own bucket under the sealed posture ([765b1bc](https://github.com/Daily-Nerd/daimon/commit/765b1bcb2152cfa9e4d24257397fb06323d5b6c3)), closes [#1524](https://github.com/Daily-Nerd/daimon/issues/1524)


### Documentation

* say the local viewer is gone and the host provides the interface ([71ad6ef](https://github.com/Daily-Nerd/daimon/commit/71ad6eff14c57a5a72510688ee303c1a4d86866e)), closes [#1521](https://github.com/Daily-Nerd/daimon/issues/1521)

## [0.89.0](https://github.com/Daily-Nerd/daimon/compare/v0.88.0...v0.89.0) (2026-12-08)


### Features

* **api:** the library readers that take a project path raise ProjectRefused for a refused sealed checkout ([a74ca25](https://github.com/Daily-Nerd/daimon/commit/a74ca259a9638abe7322365fae84276cfd38ca32)), closes [#1519](https://github.com/Daily-Nerd/daimon/issues/1519)
* **loops:** an accepted request can wait on blockers, shown in the inbox, the MCP inbox and the owed panel ([07d5ad6](https://github.com/Daily-Nerd/daimon/commit/07d5ad67a996a48e3e634737d7daa5b5065f6fce)), closes [#1516](https://github.com/Daily-Nerd/daimon/issues/1516)


### Bug Fixes

* **cli:** a read of a refused sealed checkout exits 2 and names the refusal code instead of answering empty ([b638695](https://github.com/Daily-Nerd/daimon/commit/b638695ff046452024f7df5b355dcec7c72fda1f)), closes [#1512](https://github.com/Daily-Nerd/daimon/issues/1512)
* **hostgit:** a refusal carries its config key as structure and a failed listing is not memoized ([6666efd](https://github.com/Daily-Nerd/daimon/commit/6666efd76d1d3b42141ab3c76d9c3e852be38a1e))
* **loops:** the note to a requester takes the channel the caller observed, never one derived from a source string ([cacb7be](https://github.com/Daily-Nerd/daimon/commit/cacb7beb56543eb0451f4b9f8d3d72b9253d2920)), closes [#1516](https://github.com/Daily-Nerd/daimon/issues/1516)
* **mcp:** each tool call runs in its own refusal scope and brief and status report the refusal in band through it ([c163c16](https://github.com/Daily-Nerd/daimon/commit/c163c162049173fc4f68e8289109e6bbb82f555d)), closes [#1519](https://github.com/Daily-Nerd/daimon/issues/1519)
* reads of the team dir are gated by DAIMON_TEAM like the writes ([82728ea](https://github.com/Daily-Nerd/daimon/commit/82728ea3d895e038070e3f82ee66444dece81623)), closes [#1513](https://github.com/Daily-Nerd/daimon/issues/1513)


### Documentation

* describe request blockers, `loops block` and the replied note, with the Spanish mirror ([f704af4](https://github.com/Daily-Nerd/daimon/commit/f704af493c4dc3e1e22d6c211827c06d2056cc15)), closes [#1516](https://github.com/Daily-Nerd/daimon/issues/1516)

## [0.88.0](https://github.com/Daily-Nerd/daimon/compare/v0.87.0...v0.88.0) (2026-12-08)


### Features

* **hostgit:** refusal codes drop the config subsection and the allowlist states why each key is safe ([b04859b](https://github.com/Daily-Nerd/daimon/commit/b04859b15e00c57adcd161cd298efa1cffb8135d)), closes [#1509](https://github.com/Daily-Nerd/daimon/issues/1509)

## [0.87.0](https://github.com/Daily-Nerd/daimon/compare/v0.86.0...v0.87.0) (2026-12-07)


### Features

* **api:** api.loops reads owed loops with a derived state and a blocked_by link ([72a23f3](https://github.com/Daily-Nerd/daimon/commit/72a23f33d27f7b1cc983705db9fa0ec8abb7fa6d)), closes [#1501](https://github.com/Daily-Nerd/daimon/issues/1501)
* **brief:** leave out the CLI commands a host says its reader cannot run ([7bfb6ed](https://github.com/Daily-Nerd/daimon/commit/7bfb6edaaac45451aa48d0cb00170d2e1b037ec9)), closes [#1502](https://github.com/Daily-Nerd/daimon/issues/1502)
* **carry:** group look-alike verify items so the brief shows each once ([9f8c050](https://github.com/Daily-Nerd/daimon/commit/9f8c0503f7d3736cfd8732c9f588a718fd8db966)), closes [#1502](https://github.com/Daily-Nerd/daimon/issues/1502)
* **configure:** one serializer readiness answer for the pre-flight, doctor, configure --check and status --json ([937a2ba](https://github.com/Daily-Nerd/daimon/commit/937a2ba44b8d8f975ed983c76380f4f5db21b6f1)), closes [#1502](https://github.com/Daily-Nerd/daimon/issues/1502)


### Bug Fixes

* **brief:** keep surfaces a leaf and move the ledger cure's reader check to display ([9d2d16f](https://github.com/Daily-Nerd/daimon/commit/9d2d16f660515c44ed6386608fab1d4437de8393)), closes [#1502](https://github.com/Daily-Nerd/daimon/issues/1502)
* **brief:** show look-alike verify items once without dropping any id from the store ([68782e3](https://github.com/Daily-Nerd/daimon/commit/68782e346676120b5431fdf8ec569b99886cf990)), closes [#1502](https://github.com/Daily-Nerd/daimon/issues/1502)
* **loops:** an opened loop skips the carry floor, cap and look-alike collapse until a closing row exists ([9b9ec3e](https://github.com/Daily-Nerd/daimon/commit/9b9ec3ef4a9e725c59bd2bbdf96a327874891f66)), closes [#1501](https://github.com/Daily-Nerd/daimon/issues/1501)
* **loops:** api.loops reads the checkpoint through the view and the architecture guards know the new sites ([e188083](https://github.com/Daily-Nerd/daimon/commit/e18808302ca7f5f584ed693ceed2e857ef8df69c)), closes [#1501](https://github.com/Daily-Nerd/daimon/issues/1501)
* **serializer:** wrap session text in every model prompt with a derived data fence ([cd40a55](https://github.com/Daily-Nerd/daimon/commit/cd40a55ec64519aa56764ebdb95f82a94304f13c)), closes [#1503](https://github.com/Daily-Nerd/daimon/issues/1503)
* **transcript:** admit generic rows by declared type and drop unknown types as unknown-row-type ([1587c90](https://github.com/Daily-Nerd/daimon/commit/1587c904fdfeb8d20dc0d97e3f044f74437c856c)), closes [#1503](https://github.com/Daily-Nerd/daimon/issues/1503)

## [0.86.0](https://github.com/Daily-Nerd/daimon/compare/v0.85.0...v0.86.0) (2026-12-07)


### Features

* add daimon_home, the one resolver for where daimon's home is ([86f91cc](https://github.com/Daily-Nerd/daimon/commit/86f91cc4c9e68660be43ca8201346d16751bf2ea))
* **api:** report why a serialize was skipped as SerializeRow.skip ([cf66259](https://github.com/Daily-Nerd/daimon/commit/cf66259ef814515bd35e7822db8c39d7676bbb70)), closes [#1494](https://github.com/Daily-Nerd/daimon/issues/1494)
* derive every package store default from the daimon home ([fdfee65](https://github.com/Daily-Nerd/daimon/commit/fdfee6510f7f3b9d3348edc4b6bcdc49c3f5848e))
* standalone hooks resolve every path through daimon_home ([049cbdf](https://github.com/Daily-Nerd/daimon/commit/049cbdf4a63acb4626af15ad7835da98acc62301))


### Bug Fixes

* **serialize:** count tool results toward the too-short gate ([9c6d1ff](https://github.com/Daily-Nerd/daimon/commit/9c6d1ffcf3cbc6919a9a88cf2ff76b0ac2d38c1b))


### Documentation

* document DAIMON_HOME and the store precedence ([496f6bb](https://github.com/Daily-Nerd/daimon/commit/496f6bbdeeef90aca5ec427988ef0992007efb1a)), closes [#1495](https://github.com/Daily-Nerd/daimon/issues/1495)
* **readme:** center the title under the logo ([1a0203e](https://github.com/Daily-Nerd/daimon/commit/1a0203e307a711303d42c321f03fcf991cd1ff7d))

## [0.85.0](https://github.com/Daily-Nerd/daimon/compare/v0.84.0...v0.85.0) (2026-12-05)


### Features

* **api:** expose the peer message grammar and id shapes ([65e55e8](https://github.com/Daily-Nerd/daimon/commit/65e55e873afec76af6847e5a15bc82d21f478ea7))
* **api:** read the requests a peer opened, closed fields only ([f7f493e](https://github.com/Daily-Nerd/daimon/commit/f7f493e74db766c79b35650808c7640cbb238c1a))

## [0.84.0](https://github.com/Daily-Nerd/daimon/compare/v0.83.0...v0.84.0) (2026-12-04)


### Features

* **authority:** derive a claim level from proof stored on the row ([8f689ff](https://github.com/Daily-Nerd/daimon/commit/8f689fff46324afec9c812f0a8b2feca21713baf))
* **requests:** keep the first verdict on a request ([7fbcd1d](https://github.com/Daily-Nerd/daimon/commit/7fbcd1d896cc46092dcbe9eb20795c5c139003fd)), closes [#1480](https://github.com/Daily-Nerd/daimon/issues/1480)
* **requests:** show the claim level of the standing verdict ([dcdde79](https://github.com/Daily-Nerd/daimon/commit/dcdde79503aced19c5bfe7fc25bd5f975d46ef72)), closes [#1480](https://github.com/Daily-Nerd/daimon/issues/1480)
* **transport:** refuse a body whose identities differ from the ingest flags ([4f47833](https://github.com/Daily-Nerd/daimon/commit/4f47833b3afa13320320d2e9bc48a41cf32cf8f4)), closes [#1480](https://github.com/Daily-Nerd/daimon/issues/1480)


### Bug Fixes

* **authority:** prove a verdict only against its own decision ([e7d6c07](https://github.com/Daily-Nerd/daimon/commit/e7d6c078958fc1028a6a71783c39696033b4f448))

## [0.83.0](https://github.com/Daily-Nerd/daimon/compare/v0.82.0...v0.83.0) (2026-12-04)


### Features

* **checks:** raise host-relay caps for enforce and warn ([298e189](https://github.com/Daily-Nerd/daimon/commit/298e189593e81921820932717b1bcdd56fb8e4cb))

## [0.82.0](https://github.com/Daily-Nerd/daimon/compare/v0.81.0...v0.82.0) (2026-12-03)


### Features

* **checks:** arm a check for the project the action acts for ([e1c0c80](https://github.com/Daily-Nerd/daimon/commit/e1c0c8091ab8512f3d26c9569f88eef13bcb1672))
* **checks:** say in ruling checks that the host relay has no hook script ([6258465](https://github.com/Daily-Nerd/daimon/commit/62584652ad2498adc37d977c3e90a17645d65487))


### Bug Fixes

* **cli:** treat KeyboardInterrupt as a cancellation, not a crash ([bb9aab8](https://github.com/Daily-Nerd/daimon/commit/bb9aab8f08aac070372cda2e06def40c08f554e9)), closes [#1470](https://github.com/Daily-Nerd/daimon/issues/1470)

## [0.81.0](https://github.com/Daily-Nerd/daimon/compare/v0.80.0...v0.81.0) (2026-12-03)


### Features

* **ledger:** resolve ledgers by identity and honour a durable column in append and rewrite ([c33745a](https://github.com/Daily-Nerd/daimon/commit/c33745a4be9c4c13a42f6a38e0e396ab77f30667))
* **transport:** add daimon transport ingest, peer list and show, and the peers line on every briefing host ([0be0f23](https://github.com/Daily-Nerd/daimon/commit/0be0f23681d74b54bc395d8ebf1a8a94c21b4b41))
* **transport:** add the peers inbound ledger with a custody-only ack, a forget step and repair ([39ea8f8](https://github.com/Daily-Nerd/daimon/commit/39ea8f8f5a454b2da16a27029bf901c1e5ccb38f))


### Bug Fixes

* **authority:** mark the pinned handsal files non-text so a CRLF checkout keeps their bytes ([036cf5a](https://github.com/Daily-Nerd/daimon/commit/036cf5af541b9d0033039e19a08ddd2272652cc0))
* **privacy:** scan every declared machine ledger for a forgotten value ([19a1a6e](https://github.com/Daily-Nerd/daimon/commit/19a1a6e659eb47d27fd7089665a9ad67c0fe191a))
* **transport:** name the org in peer show and refuse an ambiguous short reference ([c3e06c3](https://github.com/Daily-Nerd/daimon/commit/c3e06c30e0ca3af882a34b5cc13d1979918307b3))
* **transport:** print the org-qualified reference in the peer list header ([a23aee0](https://github.com/Daily-Nerd/daimon/commit/a23aee0c705c23d716f8a5394043e0fbed619419))
* **transport:** read the handsal act bound on demand so the briefing never depends on the registry ([563d83d](https://github.com/Daily-Nerd/daimon/commit/563d83defa556c1cf3ae82dd0a5cf184b241463c))
* **transport:** refuse custody while the forget set cannot be fully known ([c5d80a2](https://github.com/Daily-Nerd/daimon/commit/c5d80a2fc88de346af4398aa53e07844d6dbce36))

## [0.80.0](https://github.com/Daily-Nerd/daimon/compare/v0.79.0...v0.80.0) (2026-12-03)


### Features

* **authority:** vendor handsal's registry and pin it, so the act size bound has a source ([e7cb3b4](https://github.com/Daily-Nerd/daimon/commit/e7cb3b4c2b4394094db40674f33a905d892ee8fe))
* **request:** read the peer admission epoch from the API, MCP and CLI ([b3a0e71](https://github.com/Daily-Nerd/daimon/commit/b3a0e71cafec0b9a1cdec38a9da33c972246d967))


### Bug Fixes

* **peer-messages:** hold a signed act up to handsal's bound and of any payload kind, and bump the admission epoch ([8767834](https://github.com/Daily-Nerd/daimon/commit/8767834f84785a9ec7b6333ac79a821eaba4b51a))

## [0.79.0](https://github.com/Daily-Nerd/daimon/compare/v0.78.0...v0.79.0) (2026-12-02)


### Features

* **transcript:** every admitted message carries authored_by, set by its host adapter ([c15a2f3](https://github.com/Daily-Nerd/daimon/commit/c15a2f320b36690e607472372801bd6861a5d4e6))


### Bug Fixes

* **serializer:** delete the auto-pin backstop and the pinned exemption it fed ([537e917](https://github.com/Daily-Nerd/daimon/commit/537e917dd679ac61ccac9f0d30155e7ae0df56a6))
* **serializer:** read authored_by instead of role for speaker, quote channel and evidence labels ([813f984](https://github.com/Daily-Nerd/daimon/commit/813f984b7d7c5d1d3dcfd515ec54f507d213231f))
* **transcript:** drop api-request-blob rows whatever role they carry ([5d4ffdc](https://github.com/Daily-Nerd/daimon/commit/5d4ffdc5dbfe8b040930b26ec49aed4b1fa1372e))


### Documentation

* **hosts:** say who wrote a message per host, with the Spanish mirror ([a3361c1](https://github.com/Daily-Nerd/daimon/commit/a3361c13ec1415b407a983fdd4a3f0cba0758afb))

## [0.78.0](https://github.com/Daily-Nerd/daimon/compare/v0.77.1...v0.78.0) (2026-12-02)


### Features

* **loops:** link an opened loop to the request or loop it belongs to ([319303c](https://github.com/Daily-Nerd/daimon/commit/319303cda9a4c0867f87990238901db1a68d9e66))
* **loops:** open a loop mid-session with daimon loops add ([a251cff](https://github.com/Daily-Nerd/daimon/commit/a251cfffd7b8d9ad0d7a17248913371167398118))

## [0.77.1](https://github.com/Daily-Nerd/daimon/compare/v0.77.0...v0.77.1) (2026-12-01)


### Bug Fixes

* **briefing:** a stale carried decision is not lifted past the cap by naming the topic ([e8f9344](https://github.com/Daily-Nerd/daimon/commit/e8f934413c15c0f730243dae3aac9cc9130517fa))
* **briefing:** keep what the baton and the active topic name above the flagged tier ([5c0d088](https://github.com/Daily-Nerd/daimon/commit/5c0d08842d0543aa80bd1ee7456fc48283797c2d))
* **checks:** derive the action deadline from the host row's hook timeout ([33fa4d8](https://github.com/Daily-Nerd/daimon/commit/33fa4d80b5bdf2243411dd47128cbccbde094061)), closes [#1446](https://github.com/Daily-Nerd/daimon/issues/1446)

## [0.77.0](https://github.com/Daily-Nerd/daimon/compare/v0.76.0...v0.77.0) (2026-12-01)


### Features

* **llm:** run serialize on the Codex CLI as a named backend ([d1ef710](https://github.com/Daily-Nerd/daimon/commit/d1ef71065770aa4c511bc2e2d4cb962860ff3aa0)), closes [#1440](https://github.com/Daily-Nerd/daimon/issues/1440)


### Bug Fixes

* **briefing:** decide a briefing line's kind by its position, not by text inside it ([7891cf6](https://github.com/Daily-Nerd/daimon/commit/7891cf69fd20821ae851add460235637bf375627))
* **briefing:** print each ruling and the baton title on one physical line ([0f178a8](https://github.com/Daily-Nerd/daimon/commit/0f178a89658cab72fd8283ba739be44c6f91d42c)), closes [#1431](https://github.com/Daily-Nerd/daimon/issues/1431)
* **checks:** a timed-out check ends the whole process tree on Windows ([3028b77](https://github.com/Daily-Nerd/daimon/commit/3028b777343c483a1e62efbc4862ad5703e2f87e))
* **checks:** keep the Windows-only ctypes call type-clean off Windows ([397f18e](https://github.com/Daily-Nerd/daimon/commit/397f18ec9901b380ccc50b6abc933f19777921b7))
* **cli:** print a stored item's text on one line in every card and listing ([415fad1](https://github.com/Daily-Nerd/daimon/commit/415fad16c9e56f8f83af30d35644685c2b4958f9)), closes [#1431](https://github.com/Daily-Nerd/daimon/issues/1431)
* **display:** one list of characters that never display, one_line owns lines and characters ([8748cc5](https://github.com/Daily-Nerd/daimon/commit/8748cc5465c745216acca4bbf27fa962160bff02))
* **forget:** ask every forgotten-value check with all the keys a text may hold ([b417a50](https://github.com/Daily-Nerd/daimon/commit/b417a50851d6a30a0a998e06c699da3fdab3b85b))
* **forget:** fold every character the display hides into the forget key ([c027bc3](https://github.com/Daily-Nerd/daimon/commit/c027bc3e6c0543ede485ca6bbc7204eb1409ec66))
* **forget:** make canonical_text a fixed point so look-alike text keeps one key ([22cb2b2](https://github.com/Daily-Nerd/daimon/commit/22cb2b28f61d7cb86bda6ef2d6cc5d3695432ca7))
* **hostgit:** say the sidecar ownership check is skipped where there is no uid ([9b747e4](https://github.com/Daily-Nerd/daimon/commit/9b747e4cd788f45ca0476ca2a35594f4fc9458bb))
* **llm:** classify codex auth failures on the CLI's own verdict lines ([7832781](https://github.com/Daily-Nerd/daimon/commit/783278130c06a87b501043ad4a54c7c612ab7968))
* **recall:** hand every reader of a hit one clean line ([fa4d0c3](https://github.com/Daily-Nerd/daimon/commit/fa4d0c3fb11e4f0772fa3f849010210d1f20c0cd))
* **view:** flatten opened checkpoint copies, put item text on one line at render ([df65b8f](https://github.com/Daily-Nerd/daimon/commit/df65b8f8f7df23470e8efb3d18e3e22ddeff291f)), closes [#1431](https://github.com/Daily-Nerd/daimon/issues/1431)
* **website:** read the landing page version from the release manifest ([fe92c51](https://github.com/Daily-Nerd/daimon/commit/fe92c511ed5c28a158770b377a26efc1abee97d7))


### Documentation

* how a host sets up the codex-cli serialize backend and what it can read ([649995d](https://github.com/Daily-Nerd/daimon/commit/649995d8387e57b99287dbd69b600dcc4dd21229)), closes [#1440](https://github.com/Daily-Nerd/daimon/issues/1440)
* what the codex-cli serialize call writes into CODEX_HOME ([197b405](https://github.com/Daily-Nerd/daimon/commit/197b4050c16419c969036cf194923b305d3668da))

## [0.76.0](https://github.com/Daily-Nerd/daimon/compare/v0.75.0...v0.76.0) (2026-11-27)


### Features

* **api:** parse the request furniture in briefing format 4 ([7071d5f](https://github.com/Daily-Nerd/daimon/commit/7071d5f1917a4aeb817ae91e99f0f86290055e93))
* **briefing:** show anchor drift in every briefing host ([6aad965](https://github.com/Daily-Nerd/daimon/commit/6aad965e6edb1406088cf68c245464976d08cc44))
* **requests:** request open says when the recipient bucket is quiet and a similarly named one is active ([3b6861f](https://github.com/Daily-Nerd/daimon/commit/3b6861fcfa6a73d310d21b85ad9cc1a2ca8c159e)), closes [#1424](https://github.com/Daily-Nerd/daimon/issues/1424)


### Bug Fixes

* **briefing:** a foreign --project shows and stamps no request panel ([13cfd35](https://github.com/Daily-Nerd/daimon/commit/13cfd35bba93a3a07ed74d132bcd1314aa2147b3))
* **briefing:** make the host API read decision inside its one identity operation ([ddd9217](https://github.com/Daily-Nerd/daimon/commit/ddd9217d785327233a12169bba7e19e3b43a0107))
* **briefing:** print the request furniture on every briefing host ([df734bd](https://github.com/Daily-Nerd/daimon/commit/df734bdd581461abf6b1231e17b351b96cb28fa7))
* **briefing:** sanitize drift entries once for the plain block and the rich panel ([ea8bed1](https://github.com/Daily-Nerd/daimon/commit/ea8bed1dae04f65add3ed63cbec6c00452c83ab7))
* **briefing:** the entry point decides the LLM render, the panels and the cross-project count ([91099ac](https://github.com/Daily-Nerd/daimon/commit/91099acc6e694e203375890b060389709c874e0b))
* **hostgit:** key declared roots by normcase(realpath) at every site ([15e4dea](https://github.com/Daily-Nerd/daimon/commit/15e4dea0603595f299ab45db3c68a7b78ac3d5e9))
* **hostgit:** one case-aware containment test for roots, and Windows-safe CI tests ([e579f46](https://github.com/Daily-Nerd/daimon/commit/e579f46a8a819a6d8c7b124876bcb2461179a106))
* **lock:** choose one platform lock primitive so bucket merge works on Windows ([ca24954](https://github.com/Daily-Nerd/daimon/commit/ca24954766026f6fad46ed651f1790b2f08855af))


### Documentation

* **api:** document the drift field and briefing format 5 ([42a9df7](https://github.com/Daily-Nerd/daimon/commit/42a9df785dcef65479bc9d2fef26dca996e66d61))
* **scars:** candidate that keeps daimon loops on prepare_view, not prepare ([5a39de1](https://github.com/Daily-Nerd/daimon/commit/5a39de183560e8f106d2f0ecbec6e82bed2dd856))
* the request furniture in every host's briefing and briefing format 4 ([48f8f67](https://github.com/Daily-Nerd/daimon/commit/48f8f6778eb4ec391f2107c35395861c8fbbf917))

## [0.75.0](https://github.com/Daily-Nerd/daimon/compare/v0.74.0...v0.75.0) (2026-11-24)


### Features

* **authority:** give every enrolled reason code an explicit machine status, with a stale status for stale_view ([072622d](https://github.com/Daily-Nerd/daimon/commit/072622dc68a9211151fc2b172e9d92f40f950c9b)), closes [#1412](https://github.com/Daily-Nerd/daimon/issues/1412)
* **website:** move the docs site to the mark E brand ([cdb86e1](https://github.com/Daily-Nerd/daimon/commit/cdb86e1cf06de3f83fbd5ef0ae94e24961799019)), closes [#1415](https://github.com/Daily-Nerd/daimon/issues/1415)


### Bug Fixes

* **buckets:** a merge never writes into a bucket another merge already folded away ([59b338d](https://github.com/Daily-Nerd/daimon/commit/59b338d2ae5959c426717bb819f3e439bf56a627)), closes [#1411](https://github.com/Daily-Nerd/daimon/issues/1411)
* **cli:** say that daimon slug takes its input literally, and warn when a path is not normalized ([0063fc1](https://github.com/Daily-Nerd/daimon/commit/0063fc10d64a77153acdbbd840c75561c5a03fb2)), closes [#1417](https://github.com/Daily-Nerd/daimon/issues/1417)
* read loop text through the read-only id lookup so a queue read never rebuilds the recall index ([c813e73](https://github.com/Daily-Nerd/daimon/commit/c813e736b35f100a83b86f141a3fcbddb07b7811)), closes [#1407](https://github.com/Daily-Nerd/daimon/issues/1407)


### Documentation

* **scars:** candidate that keeps every by-id recall read on the read-only lookup ([5d78ae3](https://github.com/Daily-Nerd/daimon/commit/5d78ae3b3800335a5f1f9fd6a6c3ba6bdb3aa444)), closes [#1407](https://github.com/Daily-Nerd/daimon/issues/1407)

## [0.74.0](https://github.com/Daily-Nerd/daimon/compare/v0.73.0...v0.74.0) (2026-11-23)


### Features

* expose one stable event id on every write verb and read ([7f8a9fa](https://github.com/Daily-Nerd/daimon/commit/7f8a9fa26ddee932c5269aa57f02a1cf1038bdb2))


### Bug Fixes

* name an unreadable sender ledger, gate the person path, and encode a missing event id as null ([448d754](https://github.com/Daily-Nerd/daimon/commit/448d7546faae42b4887c17071d8ddc1d95d517b7))
* refuse a recipient verb for a request that was never sent here ([36932a3](https://github.com/Daily-Nerd/daimon/commit/36932a3e23c32d0f08592d491ce538ff26ea9689))


### Documentation

* **scars:** candidate for the per-channel guard on recipient verbs ([cfad7e2](https://github.com/Daily-Nerd/daimon/commit/cfad7e2a3486a50c8dadb699277eff7131b4c37c))

## [0.73.0](https://github.com/Daily-Nerd/daimon/compare/v0.72.0...v0.73.0) (2026-11-23)


### Features

* **api:** write_handoff, an in-process baton writer that is always agent tier ([7152e58](https://github.com/Daily-Nerd/daimon/commit/7152e58a93bb55532c4aab1d6be17c8e97905ba7))
* **buckets:** doctor suggests and merge allows folding a live worktree bucket ([a79356d](https://github.com/Daily-Nerd/daimon/commit/a79356de5b7b7318e38a26cc8cf463cafc926b99))
* **hostgit:** ask a repository's own worktree list who its linked worktrees are ([2c936d3](https://github.com/Daily-Nerd/daimon/commit/2c936d3e62e586d106050d97a7bd700586f4d87d))
* **identity:** a linked worktree uses its main repository's bucket ([fd467fd](https://github.com/Daily-Nerd/daimon/commit/fd467fd516dfb0b1e646a7bcda8af6a9d9698129))
* **import:** accept a transcript recorded under a former root of the bucket ([b5707ef](https://github.com/Daily-Nerd/daimon/commit/b5707ef4a4c05720cc48e1ff317127d165e5cf9f)), closes [#1384](https://github.com/Daily-Nerd/daimon/issues/1384)


### Bug Fixes

* **briefing:** keep terminal instructions in foreign text away from the reader ([b379dbc](https://github.com/Daily-Nerd/daimon/commit/b379dbc63058ebfcf79de9e203f8389f88946fdf))
* **briefing:** read the baton in the shared preparation so every host shows it ([30964e3](https://github.com/Daily-Nerd/daimon/commit/30964e37acfea8c86cac41f1dddf874d80290f5c))
* **bucket:** print a merge for a collision that runs as printed ([6ccf3fb](https://github.com/Daily-Nerd/daimon/commit/6ccf3fb483c4e19aed6da445ba548e3ed9b8c246)), closes [#1384](https://github.com/Daily-Nerd/daimon/issues/1384)
* **buckets:** name the fold target through the bucket owner and keep the census honest ([e425275](https://github.com/Daily-Nerd/daimon/commit/e42527507ea1e275abf3229d9eac67045d2a718a))
* **handoff:** label the baton by the tier its row was written at ([739a20a](https://github.com/Daily-Nerd/daimon/commit/739a20aa282855a5205c8e765e2e2dfd81354b45))
* **hostgit:** key the worktree memo on what the answer depends on ([ec219a6](https://github.com/Daily-Nerd/daimon/commit/ec219a64c983914025e9b6b4c61786d95ce6c33a))
* **identity:** the folder a session binds is the main for a worktree ([01be5c8](https://github.com/Daily-Nerd/daimon/commit/01be5c8df097ac4be6b5b462c8e568b133fdff94))


### Documentation

* **bucket:** linked worktrees use their main repository's bucket ([7ce2449](https://github.com/Daily-Nerd/daimon/commit/7ce2449ba5d6f32259c79229e7f5309fa1ef2ee2))
* describe the final project identity model in concepts and references ([458cb02](https://github.com/Daily-Nerd/daimon/commit/458cb02526456d853dc77c5be108e90d55eda015)), closes [#1384](https://github.com/Daily-Nerd/daimon/issues/1384)
* **guides:** move daimon to a new machine or folder, run end to end as a test ([32dcd59](https://github.com/Daily-Nerd/daimon/commit/32dcd59dc980ac5273e8ea0026c25408870e2f65)), closes [#1384](https://github.com/Daily-Nerd/daimon/issues/1384)
* **scars:** candidate for a printed repair command that its own verb refuses ([a14825b](https://github.com/Daily-Nerd/daimon/commit/a14825ba0e4cbf99ce68c6d56e415a43870d8685))
* **scars:** candidate on binding a worktree through the main's own list ([faee698](https://github.com/Daily-Nerd/daimon/commit/faee69804074908cc6e8f6531ead83d2a3f1479e))

## [0.72.0](https://github.com/Daily-Nerd/daimon/compare/v0.71.0...v0.72.0) (2026-11-23)


### Features

* **buckets:** add the stamp and doctor surveys with an identity record ([a22383e](https://github.com/Daily-Nerd/daimon/commit/a22383edf5371f721d4b38c504fcdc98074cbf9f))
* **buckets:** fold one bucket into another with merge_buckets ([4de210c](https://github.com/Daily-Nerd/daimon/commit/4de210c3836ef5120d0ed78f043d1e209b965fe5))
* **buckets:** stamp roots exclusively and register the birth staging dir ([fcdb20a](https://github.com/Daily-Nerd/daimon/commit/fcdb20ad3a7403529c344cfc3d3b8a6388977d89))
* **cli:** add bucket adopt and bucket remap, the explicit rebind verbs ([c718bb0](https://github.com/Daily-Nerd/daimon/commit/c718bb00db72d88fdd89fddba87433443e0a01c3))
* **cli:** add bucket merge, doctor and stamp ([7b8df68](https://github.com/Daily-Nerd/daimon/commit/7b8df68cb7f04f32aefda1a61fcb3fa022af87d5))
* **identity:** one scan per operation, children by root, migrate asks the resolver ([cdee095](https://github.com/Daily-Nerd/daimon/commit/cdee0959de4b0e258fc9e36690fec7b32cf35c09))
* **identity:** resolve a location through the recorded roots and birth a bucket by rename ([ee0a99e](https://github.com/Daily-Nerd/daimon/commit/ee0a99e26d709b9b6c30e2333ce1c0790a27b78f))
* **identity:** tell the agent when no memory is bound to the folder ([e683fc8](https://github.com/Daily-Nerd/daimon/commit/e683fc8cfce1d718fbf0b56c9640c6a5d85c6838))


### Bug Fixes

* **briefing:** colon quote separator and one definition of the greeting ([a7cbccd](https://github.com/Daily-Nerd/daimon/commit/a7cbccdf0418ae315006d03ab31bb997c0c70ef6))
* **buckets:** decide sameness by the filesystem and record before removing ([bac1efc](https://github.com/Daily-Nerd/daimon/commit/bac1efc25a1c05d055a4ab07f1b64cd99e86a425))
* **buckets:** fail closed when a destructive merge cannot take its locks ([5fc478e](https://github.com/Daily-Nerd/daimon/commit/5fc478edc3ddd31b5e5e13cb6896b0827bba55a4))
* **hooks:** speak for an unbound folder instead of reading its notice as silence ([de9f20f](https://github.com/Daily-Nerd/daimon/commit/de9f20f2a4742d67798902d59ff7febacfbd69cf))
* **identity:** a blocking server verb is not one operation ([c2ec7f7](https://github.com/Daily-Nerd/daimon/commit/c2ec7f777e12592fe77854db729b9bba474aa4db))
* **identity:** bind the folder a session opens, close the rebind guards, quiet worktrees for now ([8ee11e4](https://github.com/Daily-Nerd/daimon/commit/8ee11e4cc3ec684aaadea4e664c857a60f43cf24))
* **identity:** finish alias-aware stamp readers and lock them with a census ([0610d54](https://github.com/Daily-Nerd/daimon/commit/0610d54093711b8412d08c9679843abab2fb5b3e)), closes [#1384](https://github.com/Daily-Nerd/daimon/issues/1384)
* **identity:** is_unbound answers false for a path holding a NUL instead of raising ([77b6510](https://github.com/Daily-Nerd/daimon/commit/77b65107622762ccbf8b57c63e7784b1487e9e6d))
* **identity:** let stamp-comparing readers follow merged-away buckets ([b93cebf](https://github.com/Daily-Nerd/daimon/commit/b93cebfe37cdc1812acc1ab55784c1af1890671c)), closes [#1384](https://github.com/Daily-Nerd/daimon/issues/1384)


### Documentation

* **identity:** say what the resolver and the claim do now, and let doctor name adopt ([b93981f](https://github.com/Daily-Nerd/daimon/commit/b93981f925e24579a32c9ac27cc1052fbc2adb8d))
* render every published briefing sample from the real renderer ([5eed50e](https://github.com/Daily-Nerd/daimon/commit/5eed50e2339a20da9066f00927fd62d7021a368b))
* **scars:** candidates for the birth rename, the resolver order and the taken name ([4ce3f51](https://github.com/Daily-Nerd/daimon/commit/4ce3f51c83a02ccc59e145793e0251e4ccfc350d))
* **scars:** candidates for the claim and owner coupling ([4a4f4d5](https://github.com/Daily-Nerd/daimon/commit/4a4f4d5724698b895a565db0e3f6f42214ca290c))
* **scars:** promote 0179 to 0184 on bucket identity, signed text and serialize partials ([8dcc95a](https://github.com/Daily-Nerd/daimon/commit/8dcc95a3c7fbe9e8599c4c0ce4aac7bc5f53ac61))

## [0.71.0](https://github.com/Daily-Nerd/daimon/compare/v0.70.0...v0.71.0) (2026-11-22)


### Features

* **serialize:** record dropped extraction calls on the checkpoint and say so in the briefing ([911eab1](https://github.com/Daily-Nerd/daimon/commit/911eab1b4b40968c78c7e5d249e599ca42aeef8d))


### Bug Fixes

* **serialize:** a chunk or perspective pass with unusable output drops out alone ([a10f1f3](https://github.com/Daily-Nerd/daimon/commit/a10f1f360a785b22d89ba9700acdd568e4f942ab))


### Documentation

* **scars:** record that one unusable partial must not fail the extraction fan-out ([eb12f16](https://github.com/Daily-Nerd/daimon/commit/eb12f16a451b23f2326503cd03c63fb4ffc7e047))

## [0.70.0](https://github.com/Daily-Nerd/daimon/compare/v0.69.0...v0.70.0) (2026-11-22)


### Features

* **authority:** build the decision a person signs and count what the signing screen will show ([e5b7d68](https://github.com/Daily-Nerd/daimon/commit/e5b7d68b6f4b91780d27c1a313d8d9270b837004)), closes [#1377](https://github.com/Daily-Nerd/daimon/issues/1377)
* **authority:** map a handsal checker answer to an outcome and read who signed a proven act ([dab7cdb](https://github.com/Daily-Nerd/daimon/commit/dab7cdb34c87bf59f7a66d69ee7c46e46eec282d)), closes [#1374](https://github.com/Daily-Nerd/daimon/issues/1374)
* **requests:** refuse an ask or a ruling that cannot be shown whole when a person signs it ([d3feccc](https://github.com/Daily-Nerd/daimon/commit/d3feccc09f3609aa0e58cbeec5504eb15420ebc5)), closes [#1377](https://github.com/Daily-Nerd/daimon/issues/1377)


### Documentation

* describe the signing size limit for asks and rulings in English and Spanish ([29005b4](https://github.com/Daily-Nerd/daimon/commit/29005b468b85be88a65b7804a10f33115def58d6)), closes [#1377](https://github.com/Daily-Nerd/daimon/issues/1377)
* **scars:** record that a handsal answer's class key is the device class ([2f86a20](https://github.com/Daily-Nerd/daimon/commit/2f86a2025a1f4cdbe4688361b06651445b700c38)), closes [#1374](https://github.com/Daily-Nerd/daimon/issues/1374)
* **scars:** record that daimon counts the signed text's rendered lines and never wraps it ([ee45df0](https://github.com/Daily-Nerd/daimon/commit/ee45df0cec60aee56d83f229b9083c0bef09fbaa)), closes [#1377](https://github.com/Daily-Nerd/daimon/issues/1377)

## [0.69.0](https://github.com/Daily-Nerd/daimon/compare/v0.68.1...v0.69.0) (2026-11-21)


### Features

* **config:** a tenant-scoped host can declare that ruling layers are readable ([39fb01e](https://github.com/Daily-Nerd/daimon/commit/39fb01e11594a5cf83bb10864e28744717a80e35))
* **heal:** daimon heal --dismiss ends an outstanding failure by hand with the final skip line, from a terminal only ([f8e64c9](https://github.com/Daily-Nerd/daimon/commit/f8e64c96783dd257b10260c7cebc78539edae9fc)), closes [#1369](https://github.com/Daily-Nerd/daimon/issues/1369)


### Bug Fixes

* **ledger:** a capture failure stays outstanding until a fact ends it, read through one byte-bounded serialize.log window shared with the hook ([8bd2aa3](https://github.com/Daily-Nerd/daimon/commit/8bd2aa3b3e9a24f9c6bef06d32b0d8a5275cc31a))


### Documentation

* **config:** document DAIMON_TENANT_LAYERS and the regenerated ruling list help ([37f0952](https://github.com/Daily-Nerd/daimon/commit/37f09521695b23b686f6767e3ae5972e1e9289bf)), closes [#1370](https://github.com/Daily-Nerd/daimon/issues/1370)
* **scars:** candidate on the lost class needing an absolute transcript path ([33859d4](https://github.com/Daily-Nerd/daimon/commit/33859d4f6cbac2c47a2e0860836987dff4900888)), closes [#1369](https://github.com/Daily-Nerd/daimon/issues/1369)
* **troubleshooting:** a failure ends by a fact, lost sessions are counted apart, status names the 4 MB window ([d98dd4b](https://github.com/Daily-Nerd/daimon/commit/d98dd4be8ad8e7491ca75847e3c9d19945a0e1b9)), closes [#1369](https://github.com/Daily-Nerd/daimon/issues/1369)

## [0.68.1](https://github.com/Daily-Nerd/daimon/compare/v0.68.0...v0.68.1) (2026-11-21)


### Bug Fixes

* **capture:** reading a file that is not a session transcript ends in a final not-a-transcript skip ([f5c24b5](https://github.com/Daily-Nerd/daimon/commit/f5c24b5ba411dcd41e79b7950e3e485bc2e06468)), closes [#1362](https://github.com/Daily-Nerd/daimon/issues/1362)
* **checks:** find the program of a command by name so wrappers cannot hide it ([d3ab21b](https://github.com/Daily-Nerd/daimon/commit/d3ab21bfa99f9b0d6858a50052f4320281251b9d)), closes [#1358](https://github.com/Daily-Nerd/daimon/issues/1358)
* **checks:** read a file flag only for the program that defines it ([53b5b5f](https://github.com/Daily-Nerd/daimon/commit/53b5b5f84c85803271a546b98813d54e08d510ea)), closes [#1358](https://github.com/Daily-Nerd/daimon/issues/1358)
* **hooks:** the catch-up sweep skips files in a host folder that are not session transcripts ([4fca58f](https://github.com/Daily-Nerd/daimon/commit/4fca58f1e87d5c659a0879e573d3bec999d2ff53)), closes [#1362](https://github.com/Daily-Nerd/daimon/issues/1362)
* **llm:** put the no-save flag right after claude and report wrapped claude commands ([12cc650](https://github.com/Daily-Nerd/daimon/commit/12cc6500dc3407e64c382a65d546e6ec0131bd5e)), closes [#1360](https://github.com/Daily-Nerd/daimon/issues/1360)
* **llm:** run any claude command without saving a session, not only the preset ([7e426b2](https://github.com/Daily-Nerd/daimon/commit/7e426b22e313e1686a2a55edf10284cd26625289)), closes [#1360](https://github.com/Daily-Nerd/daimon/issues/1360)
* **store:** the events fold reads lifecycle rows only, so a new event kind cannot hide an item ([7a3a790](https://github.com/Daily-Nerd/daimon/commit/7a3a79025f2f0a254deaaffc6204d7db69776515)), closes [#1363](https://github.com/Daily-Nerd/daimon/issues/1363)
* **tests:** the vocabulary gate reads prose only, so code spans and fenced blocks are not matched ([3ae9caa](https://github.com/Daily-Nerd/daimon/commit/3ae9caa933f19af5cfb19ecf4b8b59c0cb55b068)), closes [#1364](https://github.com/Daily-Nerd/daimon/issues/1364)


### Documentation

* **scars:** scar 0025 says the current fold ignores other kinds and old readers still do not ([b6c4a49](https://github.com/Daily-Nerd/daimon/commit/b6c4a494151770b298211c2ef5589e8fc2e81d95)), closes [#1363](https://github.com/Daily-Nerd/daimon/issues/1363)

## [0.68.0](https://github.com/Daily-Nerd/daimon/compare/v0.67.2...v0.68.0) (2026-11-16)


### Features

* **briefing:** both recipient panels and the decide card show a request's severity, and the decide queue orders blocking, then severity, then oldest ([65633a8](https://github.com/Daily-Nerd/daimon/commit/65633a835f9891675d732b6163d427d1b6fb4ddd))
* **cli:** request open takes --severity and --severity-reason, request severity changes it, and list and inbox take --min-severity ([9cb5c93](https://github.com/Daily-Nerd/daimon/commit/9cb5c9331df8f01cca31016be0ec48395bb923b7))
* **mcp:** requests_inbox takes an optional min_severity argument whose enum is the severity table ([4fe7d43](https://github.com/Daily-Nerd/daimon/commit/4fe7d438993ced5ed4dd32a2e645a54ef93f46e8))
* **peer-messages:** admit decides whether this machine can take custody of a message another person sent, and only Custody can lead to an acknowledgement ([a4357e5](https://github.com/Daily-Nerd/daimon/commit/a4357e5b42308da93c58866c500dc19c553ff1c7))
* **requests:** a sender withdraws its own request, and each request event applies only from its role's bucket ([3beea8d](https://github.com/Daily-Nerd/daimon/commit/3beea8d40cb8f52110223b59341971e80b6ec6bf))
* **requests:** every request folds with a severity, set at open or changed by the sender's own severity_set event ([4500025](https://github.com/Daily-Nerd/daimon/commit/4500025d1ac26d13973af6892a0bcd492924e646))
* **requests:** is_request_id and MAX_TEXT_CHARS are the public names for the request id check and the prose bound ([6f0dbb5](https://github.com/Daily-Nerd/daimon/commit/6f0dbb5bc5fb2d38bf5b360dd178bad2644bb650))
* **requests:** severity_reason is registered prose, so forget, the audit and every masked surface cover it ([00648ac](https://github.com/Daily-Nerd/daimon/commit/00648aca5d0a22c05afe86516f7f798698828c12))
* **requests:** the recipient's capped feeds sort by severity then recency, and request list and inbox take a min-severity filter ([12865ef](https://github.com/Daily-Nerd/daimon/commit/12865ef59857ed47389dbbe1ca8682bf1e1d1b93))


### Bug Fixes

* **requests:** a sender no longer sees a pending done claim's text before the recipient accepts ([df1308b](https://github.com/Daily-Nerd/daimon/commit/df1308b381ab0fa928606412c70e0e8b19ab7760))
* **requests:** fold takes one FoldInputs bundle from fold_inputs and decide names a failed fold ([3c39178](https://github.com/Daily-Nerd/daimon/commit/3c3917800b37469ef0729414894a867a50afd535))
* **requests:** resolve an aliased recipient in one place so decide counts it like the sender surfaces ([02dd31b](https://github.com/Daily-Nerd/daimon/commit/02dd31b701de78d31675ab0119400a7693832c77))
* **requests:** say once, in every surface an agent reads, that closing an accepted request needs no human ([fb3e046](https://github.com/Daily-Nerd/daimon/commit/fb3e046bc4494d4509bbc97cc344d123366fb266))
* **requests:** the pre-rule role exemption covers only events that existed at ROLE_RULE_FROM_NS, so a backdated withdrawn row no longer bypasses the role check ([3abf93d](https://github.com/Daily-Nerd/daimon/commit/3abf93db7ad24178591ed33986014cfcb2d8e9e3))
* **requests:** the role rule applies only to rows ordered at or after ROLE_RULE_FROM_NS, so older ledgers keep their meaning ([232350f](https://github.com/Daily-Nerd/daimon/commit/232350f60580a511c4257045eeca1f0c48ebaf7e))
* **store:** every bucket-creating writer stamps the bucket root, and merges keep it ([8a15201](https://github.com/Daily-Nerd/daimon/commit/8a152018a871cbd45f09b77ed3e44529b12a8355))
* the skills stop telling agents to run reverify or reject, and forget --republish help no longer promises a future release ([b9e305a](https://github.com/Daily-Nerd/daimon/commit/b9e305a58caf6f63f385b215de541f3dbacb9792))


### Documentation

* align public docs with the code on accept rules, quarantine, hook installers and host lists ([b68ae3e](https://github.com/Daily-Nerd/daimon/commit/b68ae3ed51719d6f6b3940e074322b98f95a69ab))
* **requests:** the skill text, the plugin skill and the website docs in English and Spanish cover --severity, request severity, --min-severity and min_severity ([7ef504e](https://github.com/Daily-Nerd/daimon/commit/7ef504efc0d0fa43e2db76d9e4f5b28647c2333a))
* **scars:** the role-rule exemption stays a frozen allowlist of events ([a6270c1](https://github.com/Daily-Nerd/daimon/commit/a6270c16b525f337dfc484f8c29ee07dffd6a43f))
* task guides for importing sessions, asking another project, deciding, correcting memory, rulings, inspecting an item, upgrading and troubleshooting, with a test that every command in them exists ([7ab5ca0](https://github.com/Daily-Nerd/daimon/commit/7ab5ca015715fb26e263dfa0f7243cc9f88c1243))
* team memory splits into explanation, setup and configuration, the trust inspector guide leaves the repo for the site, and the historical design documents have one index ([89bbc78](https://github.com/Daily-Nerd/daimon/commit/89bbc780900f99f33b20565a2f8776f29c5de21f))
* the CLI reference has its own sidebar category ([d5f8c8f](https://github.com/Daily-Nerd/daimon/commit/d5f8c8f879368bb0d602239dbe390eff12e035e2))
* the CLI reference is generated from the argparse parsers, one page per command group, and a test fails when a page is stale ([85210d0](https://github.com/Daily-Nerd/daimon/commit/85210d02dfffce3cb3a4602bcf42e2e7eeba0d0f))
* the configuration reference moves to reference/, the old address redirects in both languages, and a test checks every docs link ([9528fc6](https://github.com/Daily-Nerd/daimon/commit/9528fc6136e7aacadba76c29a5877b237a31ff46))
* the lines this pass touched use colons instead of dashes ([36cea4e](https://github.com/Daily-Nerd/daimon/commit/36cea4eb6af7b432f1546831171cb8528f3dcc80))
* the MCP tool table is generated from the server's tool schemas and checked for staleness ([8253132](https://github.com/Daily-Nerd/daimon/commit/825313225f10920f1be97ce6702cb98f8e065c44))

## [0.67.2](https://github.com/Daily-Nerd/daimon/compare/v0.67.1...v0.67.2) (2026-11-14)


### Bug Fixes

* **request:** name the effect of every row a request verb writes ([299220e](https://github.com/Daily-Nerd/daimon/commit/299220ec0e3b4a5108f98233b254316f108aacd0)), closes [#1333](https://github.com/Daily-Nerd/daimon/issues/1333)


### Documentation

* **mcp:** say tool-name blocking is not the cross-project boundary ([a8e7e06](https://github.com/Daily-Nerd/daimon/commit/a8e7e0664586989557bf6c27134579777bd1ef01))

## [0.67.1](https://github.com/Daily-Nerd/daimon/compare/v0.67.0...v0.67.1) (2026-11-11)


### Bug Fixes

* **brief:** every briefing entrance says a fresher checkpoint is being written ([cce332c](https://github.com/Daily-Nerd/daimon/commit/cce332ce19c11b9c2e0800ef32c68ae64110cf6e)), closes [#1328](https://github.com/Daily-Nerd/daimon/issues/1328)
* **hostgit:** admit editor metadata and brief refusals ([0f8a5e8](https://github.com/Daily-Nerd/daimon/commit/0f8a5e8b6e01a1165492eaa4f60b5658d0656839)), closes [#1324](https://github.com/Daily-Nerd/daimon/issues/1324)
* **skill:** install daimon-end on every host with a skills directory ([2e0737d](https://github.com/Daily-Nerd/daimon/commit/2e0737d43c890d14d6be4f002cb325bec3d3f49f)), closes [#1327](https://github.com/Daily-Nerd/daimon/issues/1327)
* **skill:** let HostSpec express a skills-only scope for Cursor global ([f956c4f](https://github.com/Daily-Nerd/daimon/commit/f956c4fb6d1b5a7ddf491b1c240b0976d464cd42)), closes [#1327](https://github.com/Daily-Nerd/daimon/issues/1327)

## [0.67.0](https://github.com/Daily-Nerd/daimon/compare/v0.66.0...v0.67.0) (2026-11-09)


### Features

* **serialize:** a host-run serialize announces itself to the ledger ([860f231](https://github.com/Daily-Nerd/daimon/commit/860f2317099b40786b66729e459f4f53acf2ed9b))


### Bug Fixes

* **requests:** the request panels and amendment readers order by the nanosecond stamp, not the rendered second ([10ebf0f](https://github.com/Daily-Nerd/daimon/commit/10ebf0f7f54c8bb2006dd98ee5f19b3a386d9c08))
* **rulings:** active rulings order by their nanosecond activation stamp, not the rendered second ([b961e9c](https://github.com/Daily-Nerd/daimon/commit/b961e9ca6a80c107584009be1201c9395d9234cb))
* **serialize:** a missing transcript settles its session as unrecoverable at once ([8e23a61](https://github.com/Daily-Nerd/daimon/commit/8e23a615a8ce9e44ba717a3770c6827297f16b4a))
* **serialize:** every error line from a named session carries its session id ([3ad2252](https://github.com/Daily-Nerd/daimon/commit/3ad2252a5d7a09c71f76dbffa6e59be0865ef5e9))
* **trust:** trust list orders by the nanosecond stamp, not the rendered second ([f94f6de](https://github.com/Daily-Nerd/daimon/commit/f94f6de5eef60d6e385cbd244d0be1d3f1d43fc9))


### Documentation

* **hosts:** any other runtime, the neutral transcript contract ([fac8dc3](https://github.com/Daily-Nerd/daimon/commit/fac8dc3da465b7469cc650d3c968ca30ff50da50))

## [0.66.0](https://github.com/Daily-Nerd/daimon/compare/v0.65.0...v0.66.0) (2026-11-09)


### Features

* **hostgit:** fetch a member clone's branch into the lead under sealed rules ([f965049](https://github.com/Daily-Nerd/daimon/commit/f965049eac4806484a4ac37a836ba64084362e79)), closes [#1308](https://github.com/Daily-Nerd/daimon/issues/1308)
* **hostgit:** hosts declare a project's identity instead of daimon deriving it ([ee569d5](https://github.com/Daily-Nerd/daimon/commit/ee569d535f711655ac3721195cea87567162b874)), closes [#1308](https://github.com/Daily-Nerd/daimon/issues/1308)
* **hostgit:** refuse sealed checkouts whose config leaves the allowlist ([8378448](https://github.com/Daily-Nerd/daimon/commit/837844877e587d0f85e45b07764122811e298940)), closes [#1308](https://github.com/Daily-Nerd/daimon/issues/1308)
* **hostgit:** sealed run and init for plumbing on host-declared checkouts ([d918c48](https://github.com/Daily-Nerd/daimon/commit/d918c485506837d4b781d79d00399783e1fc75b7)), closes [#1308](https://github.com/Daily-Nerd/daimon/issues/1308)


### Documentation

* **hostgit:** host-facing page for the sealed surface ([276ed41](https://github.com/Daily-Nerd/daimon/commit/276ed41b0e6dcf9ee888cdae7aedd04ad6ae17c5)), closes [#1308](https://github.com/Daily-Nerd/daimon/issues/1308)

## [0.65.0](https://github.com/Daily-Nerd/daimon/compare/v0.64.3...v0.65.0) (2026-11-08)


### Features

* **hostgit:** sealed posture pins the git directory and refuses redirected checkouts ([db52045](https://github.com/Daily-Nerd/daimon/commit/db52045dd989527efce906e15b62017696953ea8))


### Bug Fixes

* **hostgit:** run every git call with hooks and fsmonitor off and check sidecar ownership ([3f0a6f8](https://github.com/Daily-Nerd/daimon/commit/3f0a6f867fc9ebc48e7ba4bcbb2779eb06483a52))
* **release:** check a release section against git ancestry ([a14c201](https://github.com/Daily-Nerd/daimon/commit/a14c201f3fb6d5dfa9871378be6bc6299cb50b5d)), closes [#1305](https://github.com/Daily-Nerd/daimon/issues/1305)


### Documentation

* **hostgit:** list the git posture variable ([0b53666](https://github.com/Daily-Nerd/daimon/commit/0b536669969619d48893524ccf89099bd05ded21))

## [0.64.3](https://github.com/Daily-Nerd/daimon/compare/v0.64.2...v0.64.3) (2026-11-08)


### Bug Fixes

* **requests:** require the receiving project's consent before an agent answers an info ask ([cf08dc3](https://github.com/Daily-Nerd/daimon/commit/cf08dc355147309c0fbd6216400ff201bc02107b))
* **requests:** start receiver consent at the release instant ([9e83b2c](https://github.com/Daily-Nerd/daimon/commit/9e83b2cd3a89008877883c0a2b239a821517caf0))

## [0.64.2](https://github.com/Daily-Nerd/daimon/compare/v0.64.1...v0.64.2) (2026-11-08)


### Bug Fixes

* **capture:** fail a transcript that has rows but no admitted conversation ([f472df0](https://github.com/Daily-Nerd/daimon/commit/f472df078a11561d52f392c84321207bef3160e0))
* **capture:** name the host bookkeeping rows and skip a file made only of them ([ca9d3e7](https://github.com/Daily-Nerd/daimon/commit/ca9d3e775f95058ba22ae9c497939f45f67c5756))
* **lifecycle:** observe the tier of an event row instead of defaulting it to human ([8845659](https://github.com/Daily-Nerd/daimon/commit/884565984c188e52ff7a4ed1b658af6c628b0962)), closes [#1293](https://github.com/Daily-Nerd/daimon/issues/1293)
* **requests:** revise and the sender's echo decide on the joined record ([4f0667c](https://github.com/Daily-Nerd/daimon/commit/4f0667c507f1dffd7603477a30085efa6e609d9f))


### Documentation

* **hosts:** document the row account and the unreadable-transcript failure ([1049b90](https://github.com/Daily-Nerd/daimon/commit/1049b909aa96ca0b1c38e4dab4e50d63eb61f767))

## [0.64.1](https://github.com/Daily-Nerd/daimon/compare/v0.64.0...v0.64.1) (2026-11-07)


### Documentation

* **scars:** candidate for the inverted PR title gate ([00c90d7](https://github.com/Daily-Nerd/daimon/commit/00c90d7f3ce528243dbf7b3ba5977c1d03590c55)), closes [#1285](https://github.com/Daily-Nerd/daimon/issues/1285)
* **scripts:** describe merge_pr.py as an optional merge and a verifier ([f8eef43](https://github.com/Daily-Nerd/daimon/commit/f8eef436b5788db96f6f285626fae68924f8c1c9)), closes [#1285](https://github.com/Daily-Nerd/daimon/issues/1285)

## [0.64.0](https://github.com/Daily-Nerd/daimon/compare/v0.63.1...v0.64.0) (2026-11-07)


### Features

* **requests:** derive a wall-clock overdue state for asks the sender still has open ([182d72c](https://github.com/Daily-Nerd/daimon/commit/182d72c29b65505f9ffa5b4955012a98e02ebfb7))
* **requests:** wall-clock overdue state for open requests, visible to the sender ([899833f](https://github.com/Daily-Nerd/daimon/commit/899833fa3627fe95e5b3ca3762f9624b07fc3acd))
* **worldcheck:** run world evidence on the MCP, host API and Hermes briefing paths ([80223bc](https://github.com/Daily-Nerd/daimon/commit/80223bca7061615e84252977dd1130eeeaf6b829))


### Bug Fixes

* **checks:** report a path that needs shell expansion as shell-expansion, not file-missing ([6af736b](https://github.com/Daily-Nerd/daimon/commit/6af736bdcb6e48d03b1909883c28f9f8a685dc19))
* **checks:** report a path that needs shell expansion as shell-expansion, not file-missing ([91178f4](https://github.com/Daily-Nerd/daimon/commit/91178f41f2196fbda3630c421a311a62cda61b5e))


### Documentation

* **claims:** publish the quote stitch rate with its re-run method ([b3770da](https://github.com/Daily-Nerd/daimon/commit/b3770dac79e790144280bb6a73b768fab81f19e3))
* point backends-tested, configuration and team at their site pages ([a5fcc29](https://github.com/Daily-Nerd/daimon/commit/a5fcc2991b1b552c3875ce1dca13be92434f681d))
* point backends-tested, configuration and team at their site pages instead of copying them ([c4c7b3b](https://github.com/Daily-Nerd/daimon/commit/c4c7b3b2ab7e0f627c081d91cfc3e532b5a4b565))
* **readme:** say what daimon does and what it is not on the first screen ([753cdb2](https://github.com/Daily-Nerd/daimon/commit/753cdb2601f5956c7abc2d66c4ee79433fd42fb4))
* **requests:** count the four request panels the brief carries ([39dfd32](https://github.com/Daily-Nerd/daimon/commit/39dfd3297375b58ed2f78b1fe811e9800273841c))
* **requests:** document the overdue state and DAIMON_REQUEST_OVERDUE_DAYS ([d36e8a5](https://github.com/Daily-Nerd/daimon/commit/d36e8a5ce6e293de249e9645c877ea89793eb904))
* **scars:** record why a tilde in a checked path is not expanded ([aae25ce](https://github.com/Daily-Nerd/daimon/commit/aae25ce0660c2b879d890e761f3b010434bc4c96))
* **site:** carry the root-only sections onto the site and publish the stitch rate ([ade7e16](https://github.com/Daily-Nerd/daimon/commit/ade7e1633d90d7eed50f1e94387eeaf1c3b2dcb8))
* **site:** carry the tenant scope, speaker, scar harvest and team gate sections the site pages lacked ([797e1d7](https://github.com/Daily-Nerd/daimon/commit/797e1d77ec247029bf961f629a9986e4c9047d29))
* **website:** say what daimon does and what it is not in the landing hero ([b6c46c5](https://github.com/Daily-Nerd/daimon/commit/b6c46c5ccac07b243a8018902b5e4cda5b695d2f))
* **website:** say what daimon does and what it is not in the landing hero ([0794630](https://github.com/Daily-Nerd/daimon/commit/07946307ccc5731a93e738379519190606706ab1)), closes [#1273](https://github.com/Daily-Nerd/daimon/issues/1273)
* **worldcheck:** evidence is recorded by whichever briefing path ran the check, not only the CLI ([17df406](https://github.com/Daily-Nerd/daimon/commit/17df40611b828510a51ae0bbd5aa9e09a09b3c45))
* **worldcheck:** MCP and Hermes briefing paths carry world evidence, with the cost stated ([e6dd056](https://github.com/Daily-Nerd/daimon/commit/e6dd056d00f0d3f227f5504e48d1f90d7354d9da))
* **worldcheck:** put the noted-line placeholder in code so MDX does not read it as a tag ([24cd873](https://github.com/Daily-Nerd/daimon/commit/24cd8733d9cb8bebcec3fa7355e3fa20750ff071))

## [0.63.1](https://github.com/Daily-Nerd/daimon/compare/v0.63.0...v0.63.1) (2026-10-30)


### Bug Fixes

* **briefing:** keep the whole brief stdout under the measured host limits ([462c7e3](https://github.com/Daily-Nerd/daimon/commit/462c7e3c61956161a386d117b51ac674da66ab4a)), closes [#1269](https://github.com/Daily-Nerd/daimon/issues/1269)

## [0.63.0](https://github.com/Daily-Nerd/daimon/compare/v0.62.0...v0.63.0) (2026-10-29)


### Features

* **import:** account for every transcript discovery read, per host ([9994949](https://github.com/Daily-Nerd/daimon/commit/99949492aea64bad0d5c2642da5dfa59286ef357)), closes [#1263](https://github.com/Daily-Nerd/daimon/issues/1263)


### Bug Fixes

* **config:** skip the git spawn for a project dir that does not exist ([0909575](https://github.com/Daily-Nerd/daimon/commit/09095758e5e9a77b0fc8ae211d6b2264c43cf48b)), closes [#1262](https://github.com/Daily-Nerd/daimon/issues/1262)
* **llm:** keep claude-cli model calls out of the host's session store ([e48933a](https://github.com/Daily-Nerd/daimon/commit/e48933abfd767fca52f69c4a8edae669eaf8f983)), closes [#1261](https://github.com/Daily-Nerd/daimon/issues/1261)
* **llm:** report a serialize run's facts on its result, not through shared state ([4490140](https://github.com/Daily-Nerd/daimon/commit/44901400460f2f6cd0b86df8dc1c0f01eb568d43)), closes [#1255](https://github.com/Daily-Nerd/daimon/issues/1255)
* **llm:** scope capture collectors per serialize ([7830aad](https://github.com/Daily-Nerd/daimon/commit/7830aad0cb46228963c4a60cc093bf9246c453ac))


### Documentation

* **configuration:** note the claude-cli preset's no-session-persistence flag ([3b10b1e](https://github.com/Daily-Nerd/daimon/commit/3b10b1e4e609066fcff19bb9cc27a8286b6ca101)), closes [#1261](https://github.com/Daily-Nerd/daimon/issues/1261)
* **import:** quote the per-host transcript account in the plan output ([d73976c](https://github.com/Daily-Nerd/daimon/commit/d73976ca8633208d2357d72431f66ff1c5ff8db5)), closes [#1263](https://github.com/Daily-Nerd/daimon/issues/1263)
* **scars:** name llm.note_fallback_used in the fallback landmine ([205ac8e](https://github.com/Daily-Nerd/daimon/commit/205ac8e31f677b3a11fe4099b6006eed5285c13c))

## [0.62.0](https://github.com/Daily-Nerd/daimon/compare/v0.61.0...v0.62.0) (2026-10-28)


### Features

* **briefing:** an imported latest gets a head note and the active topic says imported ([e9e37ca](https://github.com/Daily-Nerd/daimon/commit/e9e37ca3099715c24668dffe63b7ae3168821374))
* **cli:** daimon import serializes the given transcripts of one project in one bounded run ([16508e6](https://github.com/Daily-Nerd/daimon/commit/16508e612ae88f877c573005e496c1b4b7cb7c9f))
* **import:** a window of captured sessions names the way to older history, in the plan and in both CLI reference rows ([45b1167](https://github.com/Daily-Nerd/daimon/commit/45b1167b5e481945892c84d2987c0c473867dc5a)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **import:** discover a project's transcripts on disk and plan the N newest, skips applied inside that window ([df85e93](https://github.com/Daily-Nerd/daimon/commit/df85e93a197c9f6a17fcfb138fedd5530fb0d2ad)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **ledger:** an import marker opens an attempt that heal never retries ([9cefcb2](https://github.com/Daily-Nerd/daimon/commit/9cefcb227c71a2c36c45f52001115e9f9879809c)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **llm:** capture_cost stamps how many calls the backends answered ([de92774](https://github.com/Daily-Nerd/daimon/commit/de92774359fcf964299d3ba01f09d5de4c968361))
* **provenance:** a session key per host, and the hosts whose transcripts record no project ([712b257](https://github.com/Daily-Nerd/daimon/commit/712b2579bc84f196df708e2c6bf567356170300e))
* **provenance:** public HOSTS and roots, one listing pattern per root, and the import table iterates the host set ([80b2910](https://github.com/Daily-Nerd/daimon/commit/80b291022bf22eca6c82947d8e0ddf769cd778eb)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **provenance:** SourceResolver.transcripts lists each host's files from its own roots ([3e68cbf](https://github.com/Daily-Nerd/daimon/commit/3e68cbfd3f661c85094cd2235914ee83d80bfe8a)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **serializer:** count the model calls a transcript's serialize will make before any spend ([4c88aea](https://github.com/Daily-Nerd/daimon/commit/4c88aead8b7240b95cb16af9822ac75145c35818))
* **serialize:** the import door stamps capture_door and marks its success line ([381f577](https://github.com/Daily-Nerd/daimon/commit/381f577f012556ae02fdcac6da1a289164a8a304)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **transcript:** read the working directory a transcript recorded ([5c2c900](https://github.com/Daily-Nerd/daimon/commit/5c2c900634384756e4057308f158022dead73122))
* **view:** open reports the import door count and when the newest imported session ended ([9a00602](https://github.com/Daily-Nerd/daimon/commit/9a0060259b35cbeed8f48a46366c4d1c8b691bb4))


### Bug Fixes

* **briefing:** a planted age key on disk is dropped before the stamp ([c280410](https://github.com/Daily-Nerd/daimon/commit/c280410466f49ed634847ef8c19b61aca2ea23dc))
* **briefing:** the import note is set only once the body has something to show ([82a6f7d](https://github.com/Daily-Nerd/daimon/commit/82a6f7dcd75669102eb0aadd83bad2829976bd33))
* **briefing:** the import note travels with the body and its facts are read on demand ([313c85a](https://github.com/Daily-Nerd/daimon/commit/313c85a02f8743a92be6c27f3aa0bf0c9a87071d))
* **carry:** a capture behind the stream's latest folds nothing backward ([aabb447](https://github.com/Daily-Nerd/daimon/commit/aabb4477858ab6fdc3401be8a0183e8b9f483f92)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **import:** a transcript root the user cannot list is one named plan line, and the other roots still list ([3c84abe](https://github.com/Daily-Nerd/daimon/commit/3c84abee9fc98bfe174316731ea5c849a7f4a4bb)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **import:** a transcript the capture reader cannot decode is the named unreadable skip, before any spend ([9bb0f3e](https://github.com/Daily-Nerd/daimon/commit/9bb0f3e4e18f49559c1c739fd65c1b73b4455c9e)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **import:** bound on spent calls, key sessions by host, accept no-project hosts on a typed --project ([5229987](https://github.com/Daily-Nerd/daimon/commit/52299870b6df571378d557870dd0b75081da381c))
* **import:** one stat decides a missing transcript, and an unreadable one is a named skip ([5c581fc](https://github.com/Daily-Nerd/daimon/commit/5c581fc58d3fa7e04e1a32520904ff5643482656))
* **import:** the reason a rootless host cannot be imported is provenance's, Gemini reads no registered root, and a Gemini path given by hand is refused by name ([ab8b5c8](https://github.com/Daily-Nerd/daimon/commit/ab8b5c82de691c0cb8b9906a73501fa7991fa2c8)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **ledger:** any success line marks a session captured for the import's done-set ([0879f41](https://github.com/Daily-Nerd/daimon/commit/0879f41622b7eeb2d5029e660f76dbddc4f30a39))
* **ledger:** every spawn line owns its attempt's reason, and a held import names its own cure ([9c94ab2](https://github.com/Daily-Nerd/daimon/commit/9c94ab2d7d1370f827b2963b23c7f88701ad4f78)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **provenance:** a Codex rollout present in both sessions and archived_sessions lists once, from sessions ([dcaaace](https://github.com/Daily-Nerd/daimon/commit/dcaaace3fae1582d485e7c17c30cb6416ae45934)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **store:** an older checkpoint never inherits a birth stamp newer than its own session ([603ad91](https://github.com/Daily-Nerd/daimon/commit/603ad919f9889d38022352a660460098806f8480)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **transcript:** recorded_cwd stops at the first row that records one, and both readers answer None on undecodable bytes ([df7d4c5](https://github.com/Daily-Nerd/daimon/commit/df7d4c5632d5d44765044c1764e4aa8eaac94ceb)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **transcript:** the end stamp is the newest stamp in the tail, and the first row is read no further than the tail size ([a3bad07](https://github.com/Daily-Nerd/daimon/commit/a3bad07a40d904b1e8bf2073126d296885d654d3)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)


### Performance Improvements

* **transcript:** last_timestamp reads a bounded tail and falls back to the whole file only when the tail has no stamp ([dbde9b8](https://github.com/Daily-Nerd/daimon/commit/dbde9b8b7ca3ff86c469adfb31bdb1f1c338735a)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)


### Documentation

* **changelog:** list each 0.61.0 change once ([6357cb6](https://github.com/Daily-Nerd/daimon/commit/6357cb6ddd4ede1c1fdd95e848170d91c4f6e68c)), closes [#1176](https://github.com/Daily-Nerd/daimon/issues/1176)
* **claims:** count the quote downgrade rate over fresh items only, 11.3% ([385a3b0](https://github.com/Daily-Nerd/daimon/commit/385a3b07ee3515b2d4b4bf5f1168f8c7d824075a))
* **cli:** document daimon import in the reference, with the Spanish mirror ([fc49c80](https://github.com/Daily-Nerd/daimon/commit/fc49c806e7b766d0908f6e43f75ca34479d9b68b))
* **cli:** the import row quotes the not-discovered line and says Gemini and Hermes cannot be imported yet, EN and ES ([9babbea](https://github.com/Daily-Nerd/daimon/commit/9babbeaf7aa000b36115a6787e4429cc83e78275)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **cli:** the import row says about, spent versus planned, every refusal and exit code ([e447900](https://github.com/Daily-Nerd/daimon/commit/e447900716b7c973804a9172385e8eae93bd5399))
* **cli:** the import row says how discovery picks the N newest and which hosts stay path-given ([e45b5fd](https://github.com/Daily-Nerd/daimon/commit/e45b5fdb36e0ea3816e44198b8e8eaa3a8fed5cd)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **hosts:** the Claude Code page says import discovers sessions by the recorded working directory ([7a6eac9](https://github.com/Daily-Nerd/daimon/commit/7a6eac980da9a13a206e96bb720990442f304529))
* **hosts:** the Codex import section points at the quickstart in its own words ([9ac0862](https://github.com/Daily-Nerd/daimon/commit/9ac0862d056287ccc600ebd3e9c3b4f4bb77f086))
* **hosts:** the Codex page says import discovers rollouts in both roots by the session_meta cwd ([9c58087](https://github.com/Daily-Nerd/daimon/commit/9c58087a241cbc767564cf2fb50edb2549eb507e))
* **hosts:** the Gemini import cell reads no registered root ([75e52a7](https://github.com/Daily-Nerd/daimon/commit/75e52a77dd5af3c01805378e77e971e8313aaa45))
* **hosts:** the Gemini page quotes its plan reason and describes the exit 2 refusal of a hand-given file ([e01fea1](https://github.com/Daily-Nerd/daimon/commit/e01fea16bf72b0d877aa198705e4649b741de289))
* **hosts:** the Gemini page says a path given with --transcript is refused ([80e4137](https://github.com/Daily-Nerd/daimon/commit/80e4137062bab4a99f62e376cb47572137ff7752))
* **hosts:** the Gemini page says import does not reach this host ([f772ca8](https://github.com/Daily-Nerd/daimon/commit/f772ca8f8715d0b405bbdd01a2a466e67dd15ad0))
* **hosts:** the host table gains an Import column from the importer capability rows ([d478046](https://github.com/Daily-Nerd/daimon/commit/d47804646389dcc81a363f262e9410519ccc4275))
* **hosts:** the Kimi import section points at the quickstart in its own words ([07b61ca](https://github.com/Daily-Nerd/daimon/commit/07b61ca53571a81cdcb8c411761ca13f801547f0))
* **hosts:** the Kimi page says import takes the wire log by path with the project typed ([cd86c8c](https://github.com/Daily-Nerd/daimon/commit/cd86c8c91bb22cb5febca593ff2a89a5c39dc4db))
* **hosts:** the unsupported row says no registered root, and the Spanish mode labels read as table cells ([09229d2](https://github.com/Daily-Nerd/daimon/commit/09229d2b0dc5fde27defe975e8d57813651a3dba))
* **hosts:** the Windsurf import section says transcript like the rest of its Spanish page and points at the quickstart in its own words ([41f1990](https://github.com/Daily-Nerd/daimon/commit/41f199079c070835d8f71fadc6ad6f250bd029b1))
* **hosts:** the Windsurf page says import takes a transcript by path with the project typed ([1d97d32](https://github.com/Daily-Nerd/daimon/commit/1d97d32ea562a5728497ec4ca6add651989aca68))
* **index:** the landing page counts six quickstart steps ([d496244](https://github.com/Daily-Nerd/daimon/commit/d49624459a2f811a7a7a15fd8a0d8e25a4bd1793))
* **quickstart:** a step fills the briefing from past sessions with daimon import, its plan, bound, resume and the imported-history note ([501acbc](https://github.com/Daily-Nerd/daimon/commit/501acbcb79b7b2d8c6869c9ab7243b9a84f48366))
* **quickstart:** Gemini is unreached by root, not by file, the compaction note is its own fact, the bound reads planned calls, and the plain path names NO_COLOR and DAIMON_PLAIN ([7428dfa](https://github.com/Daily-Nerd/daimon/commit/7428dfae2389bbab3fb844536fe4df58f7146f21))
* **quickstart:** the plan's not-discovered line names gemini by its missing root and hermes by its missing file ([163e2d4](https://github.com/Daily-Nerd/daimon/commit/163e2d437403f58f16bafb486672000fd6361de3))
* **readme:** say what heal, the Windsurf adapter and team attribution do ([6f2c381](https://github.com/Daily-Nerd/daimon/commit/6f2c3818a990ff0b3a70ad00acfb63bee6fc2991))
* **schema:** capture_door names its reader in the field table and the published schema ([6c113b9](https://github.com/Daily-Nerd/daimon/commit/6c113b959e0c1018334bb8b26fbeea8a3c0bd822))
* **schema:** describe capture_door as stamped with no reader yet ([e3ada11](https://github.com/Daily-Nerd/daimon/commit/e3ada1141241d77eb40ff9ad8eda1df23dc4c8f9)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)
* **schema:** one constant names the capture_door key and the table says the count can shrink ([8e28a6f](https://github.com/Daily-Nerd/daimon/commit/8e28a6f882938f100fb4a2f0c5082d4533e2eefe))
* **transcript:** recorded_cwd names the one row shape where its line split could change the answer ([a28130e](https://github.com/Daily-Nerd/daimon/commit/a28130e731608482326859546809556e897f6290)), closes [#1236](https://github.com/Daily-Nerd/daimon/issues/1236)

## [0.61.0](https://github.com/Daily-Nerd/daimon/compare/v0.60.0...v0.61.0) (2026-10-26)


### Features

* **llm:** record what each LLM call cost from the usage the backend printed ([30cd91d](https://github.com/Daily-Nerd/daimon/commit/30cd91da3264b21f8a8fb78bcdcfcf2563bcc17f)), closes [#1235](https://github.com/Daily-Nerd/daimon/issues/1235)
* **provenance:** the quote receipt records the message roles behind its binding ([9b1dfbb](https://github.com/Daily-Nerd/daimon/commit/9b1dfbbc957f9ff011531ad2b3ab9ab2fdee10b5)), closes [#1237](https://github.com/Daily-Nerd/daimon/issues/1237)
* **refutations:** overturn and retire record why a record ended, rejected or retired ([641c545](https://github.com/Daily-Nerd/daimon/commit/641c5456f9469ff6b41ea1517cf3a78600a0da93)), closes [#1238](https://github.com/Daily-Nerd/daimon/issues/1238)
* **serialize:** stamp capture_cost on every checkpoint from the run's call records ([d52eb80](https://github.com/Daily-Nerd/daimon/commit/d52eb805efa3914b02e08ebf365a98c764266940)), closes [#1235](https://github.com/Daily-Nerd/daimon/issues/1235)
* **stats:** daimon stats reports whose words the fresh verified quotes are, by role ([982851e](https://github.com/Daily-Nerd/daimon/commit/982851ec82d48b3617b5c8a9b420645e660b8d39)), closes [#1237](https://github.com/Daily-Nerd/daimon/issues/1237)
* **stats:** one tokens line over the capture window, read from checkpoints only ([605540b](https://github.com/Daily-Nerd/daimon/commit/605540b208d4b1683b2ff2a7a60e0d74206d64f5)), closes [#1235](https://github.com/Daily-Nerd/daimon/issues/1235)


### Bug Fixes

* **hooks:** the hook library resolves serialize.log, the heartbeats and the crash sink through DAIMON_LOG_DIR the way the CLI does ([d737d48](https://github.com/Daily-Nerd/daimon/commit/d737d4854cc1882e7bee26b5b1083a03c2d1fc1f)), closes [#1234](https://github.com/Daily-Nerd/daimon/issues/1234)
* **provenance:** a transcript-scan receipt records the channels that account for the quote ([1560514](https://github.com/Daily-Nerd/daimon/commit/1560514f5d6a0bf50c125438edcb296cd29729fe)), closes [#1237](https://github.com/Daily-Nerd/daimon/issues/1237)
* **serialize:** open the per-run LLM collectors in the shared pipeline so each capture bills only its own calls ([1a1c864](https://github.com/Daily-Nerd/daimon/commit/1a1c8642df06fc1c385b8af41cafd970b333cdca)), closes [#1235](https://github.com/Daily-Nerd/daimon/issues/1235)
* **stats:** the fresh-only quote walk drops carried copies before the once-per-id rule ([5d494a2](https://github.com/Daily-Nerd/daimon/commit/5d494a242d2d41b716b72262de1029212b577d99)), closes [#1237](https://github.com/Daily-Nerd/daimon/issues/1237)
* **stats:** the tokens line prints no dollar figure until a capture reported one and tells write-checkpoint records from pre-stamp ones ([f36814c](https://github.com/Daily-Nerd/daimon/commit/f36814c638bc014d6e80cb4bf5769f8149f3830e)), closes [#1235](https://github.com/Daily-Nerd/daimon/issues/1235)


### Documentation

* **changelog:** list each 0.60.0 change once ([6b17ca8](https://github.com/Daily-Nerd/daimon/commit/6b17ca8837a61340e9beedcf9f6ef8ed5527b63d))
* **config:** DAIMON_LOG_DIR moves the hooks' ledger and heartbeats together with the CLI's ([aadc601](https://github.com/Daily-Nerd/daimon/commit/aadc601408c4bec8462ccc82a9296c50d8920dde)), closes [#1234](https://github.com/Daily-Nerd/daimon/issues/1234)
* **hooks:** the fallback breadcrumb docstrings say why their log directory stays a literal ([62a9e63](https://github.com/Daily-Nerd/daimon/commit/62a9e63d4527e4082a4ad020e49fbef0ef8d75f5)), closes [#1234](https://github.com/Daily-Nerd/daimon/issues/1234)
* **scars:** scar 0043 records that paths get no exception and only the hung-after threshold stays process-env-only ([36fc685](https://github.com/Daily-Nerd/daimon/commit/36fc685b122c208610b9b2d7dd9d9d1c86a4fcb0)), closes [#1234](https://github.com/Daily-Nerd/daimon/issues/1234)
* **website:** rulings and refutations pages name the rejected and retired labels and the evidence rule ([c3ad3a2](https://github.com/Daily-Nerd/daimon/commit/c3ad3a20fceb6ad138f9b177b386d23ab4141c3f)), closes [#1238](https://github.com/Daily-Nerd/daimon/issues/1238)
* **website:** rulings and refutations pages say what daimon decide shows for a candidate ([5cb7623](https://github.com/Daily-Nerd/daimon/commit/5cb7623e9f89f1408ba92bdeba7feaf9abd70fc6)), closes [#1238](https://github.com/Daily-Nerd/daimon/issues/1238)
* **website:** the daimon stats reference row reads without an em-dash in both languages ([6fe00ef](https://github.com/Daily-Nerd/daimon/commit/6fe00ef813c877233ec892eca7201a8e03a20df7)), closes [#1235](https://github.com/Daily-Nerd/daimon/issues/1235)
* **website:** the stats reference says a quote both channels hold reads as mixed on a scan receipt ([910ad86](https://github.com/Daily-Nerd/daimon/commit/910ad86b0cd06dad5659d68839f29f9a76e99e10)), closes [#1237](https://github.com/Daily-Nerd/daimon/issues/1237)

## [0.60.0](https://github.com/Daily-Nerd/daimon/compare/v0.59.2...v0.60.0) (2026-10-23)


### Features

* **team:** team init writes a .gitattributes that merges the published ledgers by union ([aa45bd7](https://github.com/Daily-Nerd/daimon/commit/aa45bd7193a74449b029c27ae1d09646fa248c72)), closes [#1174](https://github.com/Daily-Nerd/daimon/issues/1174)
* **team:** team status reports the current project's quarantines not yet published ([73425bd](https://github.com/Daily-Nerd/daimon/commit/73425bdacab5524829b92b3193f960c04eee6172)), closes [#1175](https://github.com/Daily-Nerd/daimon/issues/1175)


### Bug Fixes

* **bench:** abort with nothing written when too many sessions that reached the serializer fail, and the workflow uploads only its own run ([6bf7b33](https://github.com/Daily-Nerd/daimon/commit/6bf7b336d0ef3aea2f02f4609864f09cd0f5735d)), closes [#344](https://github.com/Daily-Nerd/daimon/issues/344)
* **team:** team status --json says null plus a reason when nothing is proven ([f3bd65a](https://github.com/Daily-Nerd/daimon/commit/f3bd65a63afdc9c5225477c17bea9d0120fee2de)), closes [#1175](https://github.com/Daily-Nerd/daimon/issues/1175)
* **team:** team sync writes and commits the merge=union rules before it merges ([98fe567](https://github.com/Daily-Nerd/daimon/commit/98fe567989e47c8d10eb4901245772546d96ec1a)), closes [#1174](https://github.com/Daily-Nerd/daimon/issues/1174)
* **team:** the attributes file union-merges itself so two clones' copies of the rules converge ([de20e79](https://github.com/Daily-Nerd/daimon/commit/de20e7967536a467a46d094efda2b4b9d026ac16)), closes [#1174](https://github.com/Daily-Nerd/daimon/issues/1174)


### Documentation

* **contributing:** the PR template and CONTRIBUTING say that release-please reads the branch commits ([74f845d](https://github.com/Daily-Nerd/daimon/commit/74f845d08e3b08008abab0babdb997d8b11563d9)), closes [#1176](https://github.com/Daily-Nerd/daimon/issues/1176)
* **team:** describe the merge=union rule team init writes, in English and Spanish ([849c6ac](https://github.com/Daily-Nerd/daimon/commit/849c6ac2266041d717ca920e553b4064b9d546c9)), closes [#1174](https://github.com/Daily-Nerd/daimon/issues/1174)
* **team:** describe the unpublished-quarantine line of team status, in English and Spanish ([362fb3a](https://github.com/Daily-Nerd/daimon/commit/362fb3acb95f523c1647a9ea7a3bba36bbde0c97)), closes [#1175](https://github.com/Daily-Nerd/daimon/issues/1175)
* **team:** sync also commits the merge rules, said in English and Spanish ([48ff6e1](https://github.com/Daily-Nerd/daimon/commit/48ff6e1237bf18c2c9c059cd57d0483e041a56c5)), closes [#1174](https://github.com/Daily-Nerd/daimon/issues/1174)
* **team:** team sync owns the merge=union rule, do not add the lines by hand, in English and Spanish ([7cfeb83](https://github.com/Daily-Nerd/daimon/commit/7cfeb8391a76b0a2c0ac70bce6f820af59ea75cf)), closes [#1174](https://github.com/Daily-Nerd/daimon/issues/1174)

## [0.59.2](https://github.com/Daily-Nerd/daimon/compare/v0.59.1...v0.59.2) (2026-10-22)


### Bug Fixes

* **cli:** one owner decides whether a CLI read leaves the project's own bucket ([398ac1d](https://github.com/Daily-Nerd/daimon/commit/398ac1d66c8110c0952895581e7e99c4b02c0cf1))
* **hooks:** the session-start hooks print the label the CLI gives them and decide no scope ([1ae739b](https://github.com/Daily-Nerd/daimon/commit/1ae739bb96065373ab37fb11b34e730bbf909f3f))
* **mcp:** the host grants cross-project reads, the model never chooses a scope ([ece15a4](https://github.com/Daily-Nerd/daimon/commit/ece15a4f7406a0e35c1d41209cdbf0fb5623b0c8)), closes [#1223](https://github.com/Daily-Nerd/daimon/issues/1223)
* **mcp:** the host grants cross-project reads, the model never chooses a scope ([#1226](https://github.com/Daily-Nerd/daimon/issues/1226)) ([d7b4b57](https://github.com/Daily-Nerd/daimon/commit/d7b4b57077f627d3f3d5cd78077f184cfd3737c3))
* **scope:** one owner decides every read scope and an unknown project reads nothing ([6a14b12](https://github.com/Daily-Nerd/daimon/commit/6a14b12ee508b7e9ec1a419c3c293be4e176b3c7))
* **scope:** one owner decides every read scope and an unknown project reads nothing ([#1224](https://github.com/Daily-Nerd/daimon/issues/1224)) ([c601e16](https://github.com/Daily-Nerd/daimon/commit/c601e16f2dcf1a2f12ce4eccc6201bcd1987cbed))
* **scope:** the CLI and the host hooks read through one scope owner ([#1227](https://github.com/Daily-Nerd/daimon/issues/1227)) ([3fb2e8f](https://github.com/Daily-Nerd/daimon/commit/3fb2e8f5708c747181f363ff1cc923d39df0f9ad))
* **store:** a project with no identity reads nothing and the persist read is its own ([4d91b48](https://github.com/Daily-Nerd/daimon/commit/4d91b487bc6ddeb34f500d72a242d36f0d4687e5))


### Documentation

* **config:** describe tenant-scoped CLI refusals and the identity-less read ([c73e537](https://github.com/Daily-Nerd/daimon/commit/c73e5372202e0b0a7d3b396873ebc5caa539a6ef))
* **hosts:** the CLI picks the briefing checkpoint, the hooks print its label ([98050a8](https://github.com/Daily-Nerd/daimon/commit/98050a8bdd1ac7832d54a04bd5c69e1ee29660b6))
* **mcp:** document DAIMON_MODEL_CROSS_PROJECT and the model-surface refusal ([5e8ad5c](https://github.com/Daily-Nerd/daimon/commit/5e8ad5c3ebf2bb4251e2be096d75559e5dd9741b)), closes [#1223](https://github.com/Daily-Nerd/daimon/issues/1223)
* **skill:** teach that cross-project reads over MCP need the host's grant ([d972b9f](https://github.com/Daily-Nerd/daimon/commit/d972b9f4ac87f21f5262726f5b199abd96ee1e91))

## [0.59.1](https://github.com/Daily-Nerd/daimon/compare/v0.59.0...v0.59.1) (2026-10-21)


### Bug Fixes

* **serialize:** fail a prompt only when the primary cannot serve it, and run it without a rescue when only the rescue cannot ([9b8c3ec](https://github.com/Daily-Nerd/daimon/commit/9b8c3ecc83c90e022cac4269f19083f246e37b3e))
* **serialize:** size merge groups to the prompt budget and fail a prompt only when the primary cannot serve it ([#1221](https://github.com/Daily-Nerd/daimon/issues/1221)) ([6eb45cb](https://github.com/Daily-Nerd/daimon/commit/6eb45cb4014a0087903421cb84c83f26ede94cfe))
* **serialize:** size merge groups to the prompt budget of the configured backend chain ([3663c23](https://github.com/Daily-Nerd/daimon/commit/3663c23da5057b6613c1f87f9c42cc39f36cea3a)), closes [#1220](https://github.com/Daily-Nerd/daimon/issues/1220)

## [0.59.0](https://github.com/Daily-Nerd/daimon/compare/v0.58.0...v0.59.0) (2026-10-21)


### Features

* **rulings:** ruling rows say when they are no longer as ratified ([#1207](https://github.com/Daily-Nerd/daimon/issues/1207)) ([d5a3807](https://github.com/Daily-Nerd/daimon/commit/d5a3807a22df5dbbc52f93750427c0052aa2e160))
* **rulings:** say when an enforcement value of a ruling is withheld ([c32ba12](https://github.com/Daily-Nerd/daimon/commit/c32ba1205c4d06ade9b007f31d8e1ca5cb1b24d3))


### Bug Fixes

* **checks:** build armed checks and the guard only from values a reader may see ([#1210](https://github.com/Daily-Nerd/daimon/issues/1210)) ([0dc1334](https://github.com/Daily-Nerd/daimon/commit/0dc1334426cca78529ab91c5ed4e703f8b4c9420))
* **checks:** build the armed-check manifest and the guard from rows a reader may see ([fbbf0e7](https://github.com/Daily-Nerd/daimon/commit/fbbf0e7f172f5cf6733958f071ab5ac6980732c3))
* **config:** resolve the git user name once per process instead of once per stamped row ([#1204](https://github.com/Daily-Nerd/daimon/issues/1204)) ([b717182](https://github.com/Daily-Nerd/daimon/commit/b7171829d03f2b1c5f8c437bc34400a8e20aea7f))
* **config:** resolve the git user name once per process per working directory ([63c99f5](https://github.com/Daily-Nerd/daimon/commit/63c99f55728445ae9cab864e73e9c32cfa701646))
* **heal:** retry marker carries project and transcript, fold reads them over the long window ([040da7a](https://github.com/Daily-Nerd/daimon/commit/040da7a65e64dfc4dd281bf4a0e38f41388033c2))
* **heal:** retry marker carries project and transcript, fold reads them over the long window ([#1215](https://github.com/Daily-Nerd/daimon/issues/1215)) ([5ea0c1a](https://github.com/Daily-Nerd/daimon/commit/5ea0c1a0cca11c94a732870829d590ed445183da))
* **refutations:** judge visible values in the view instead of diffing masked rows ([b1ceee6](https://github.com/Daily-Nerd/daimon/commit/b1ceee6ce81d513b8e69c00ab766592617e747b6))
* **refutations:** match refute search over the values a reader may see ([444d636](https://github.com/Daily-Nerd/daimon/commit/444d636ddf368eae33e3282092d007e41fe04ca0))
* **refutations:** match refute search over the values a reader may see ([#1212](https://github.com/Daily-Nerd/daimon/issues/1212)) ([fbd3480](https://github.com/Daily-Nerd/daimon/commit/fbd34809d0af209e1cdb73effb9fdafb9e3e47f6))
* **serialize:** reject a model dict with the wrong envelope shape at the parse boundary ([ea40e26](https://github.com/Daily-Nerd/daimon/commit/ea40e2632e2972f9d5fef0a58793fcd5aff6f494))
* **serialize:** reject a partial with the wrong envelope shape at the parse boundary ([#1219](https://github.com/Daily-Nerd/daimon/issues/1219)) ([539066d](https://github.com/Daily-Nerd/daimon/commit/539066d76ae2a6a2230917a27c37f751b57b6c4c))
* **serialize:** reject misplaced envelope fields, accept an absent block in a partial ([2f7991c](https://github.com/Daily-Nerd/daimon/commit/2f7991c8309f367386c6a6e319c060bae858e61d))


### Documentation

* add SECURITY.md with private vulnerability reporting ([a5ba745](https://github.com/Daily-Nerd/daimon/commit/a5ba7452c3e9859cfc4eb47b98ca04dd0c598070))
* **scars:** candidate for subprocess helpers that gain per-row callers ([6670bd2](https://github.com/Daily-Nerd/daimon/commit/6670bd24349bc83951a29be7a115f6a7e6680de5))

## [0.58.0](https://github.com/Daily-Nerd/daimon/compare/v0.57.0...v0.58.0) (2026-10-17)


### Features

* **brief:** carried notes that name a PR, branch, file or dependency show when they were noted ([9dac0ca](https://github.com/Daily-Nerd/daimon/commit/9dac0ca6671a5634061a97e055e638ee817a6009))
* **brief:** carried notes that name a PR, branch, file or dependency show when they were noted ([#1197](https://github.com/Daily-Nerd/daimon/issues/1197)) ([ab584ee](https://github.com/Daily-Nerd/daimon/commit/ab584ee98ab7084c40ed5db5f959de08baa0e475))
* **cli:** request open and revise take --title ([451fad6](https://github.com/Daily-Nerd/daimon/commit/451fad656928130c0e0eddb303f293eb1a707585))
* **requests:** lead with the sender's title wherever a request is titled ([8139a6c](https://github.com/Daily-Nerd/daimon/commit/8139a6c10cb827ad5713bcddc89f943175a5165e))
* **requests:** optional sender-set title on a request ([047b203](https://github.com/Daily-Nerd/daimon/commit/047b2035b422942f540dfdedb49627281e3f3781))
* **requests:** optional sender-set title on a request ([#1202](https://github.com/Daily-Nerd/daimon/issues/1202)) ([b7c3c58](https://github.com/Daily-Nerd/daimon/commit/b7c3c58899c988a51d036844547de2344098d523))
* **stats:** worldcheck per-note rates ([5496b00](https://github.com/Daily-Nerd/daimon/commit/5496b005ba8975f194bb15df43a5585e6b70b87c)), closes [#1184](https://github.com/Daily-Nerd/daimon/issues/1184)
* **worldcheck:** record the first confirmed and contradicted outcome per note ([53b1893](https://github.com/Daily-Nerd/daimon/commit/53b189385a82ae1f3a8400f34dba052d307a296a)), closes [#1184](https://github.com/Daily-Nerd/daimon/issues/1184)
* **worldcheck:** record the first confirmed and contradicted outcome per note ([#1201](https://github.com/Daily-Nerd/daimon/issues/1201)) ([d4e051e](https://github.com/Daily-Nerd/daimon/commit/d4e051e7fc37f8819fa9862a8383f4435e40f724))
* **worldcheck:** stamp each carried item with its text claim's own outcome ([2eeefb2](https://github.com/Daily-Nerd/daimon/commit/2eeefb203aac0f8de583b01f1efd19917b932d7f))
* **worldcheck:** usage tokens name the project ([9d203e7](https://github.com/Daily-Nerd/daimon/commit/9d203e72b5b3f8fd9f734e1ba24a56257a2babf1)), closes [#1184](https://github.com/Daily-Nerd/daimon/issues/1184)


### Bug Fixes

* **decide:** title ruling rows by subject and show the verdict under it ([#1129](https://github.com/Daily-Nerd/daimon/issues/1129)) ([2187bbb](https://github.com/Daily-Nerd/daimon/commit/2187bbbf38d928554c1c5290bad0c30a3b22df4b))
* **decide:** title ruling rows by subject and show the verdict under it ([#1200](https://github.com/Daily-Nerd/daimon/issues/1200)) ([76ac7ce](https://github.com/Daily-Nerd/daimon/commit/76ac7cec81225d27bb8f3cc2fba4ded32a0877ce))


### Documentation

* **brief:** explain the noted line on carried notes, English and Spanish ([a52a29c](https://github.com/Daily-Nerd/daimon/commit/a52a29cc98b3579673df8d4f64ad5341d1d73ab4))
* **request:** teach --title in the skill and the request docs ([5b4e094](https://github.com/Daily-Nerd/daimon/commit/5b4e094bc66a5e1110a3764cb7c5f963d7e99536))
* **skill:** teach that the noted time is capture, not state ([94a3e3b](https://github.com/Daily-Nerd/daimon/commit/94a3e3bcc6779f07f50e5daddb394ea8bb7aaecf))

## [0.57.0](https://github.com/Daily-Nerd/daimon/compare/v0.56.0...v0.57.0) (2026-10-16)


### Features

* **api:** heal_plan and heal_all let a host plan and launch serialize repairs ([#1194](https://github.com/Daily-Nerd/daimon/issues/1194)) ([fe3c0ae](https://github.com/Daily-Nerd/daimon/commit/fe3c0aeb1e5829a6a950a37fb1d37948a169e4f9))
* **api:** heal_plan reads the heal plan and heal_all launches the detached heal child ([2488002](https://github.com/Daily-Nerd/daimon/commit/24880021c3f33509d46f74e21a9f5a3f82b724c1))
* **api:** render_briefing returns the machine briefing and a format version ([c6a002f](https://github.com/Daily-Nerd/daimon/commit/c6a002f211460f329abde95fb4d6553d50432a0f))
* **api:** render_briefing returns the machine briefing and a format version ([#1196](https://github.com/Daily-Nerd/daimon/issues/1196)) ([7353dc5](https://github.com/Daily-Nerd/daimon/commit/7353dc50cc0629c37eec495fb0d0e6fbb5228594))
* **config:** settings_override and log_dir_override scope config to the calling context ([668c93c](https://github.com/Daily-Nerd/daimon/commit/668c93c44f0643030eac6b3126649051b68bcc28))
* **heal:** daimon heal --all runs every healable session serially under one lock ([1eb0b38](https://github.com/Daily-Nerd/daimon/commit/1eb0b38b4af928337d372cc5c57295177d4e77c9))
* **heal:** daimon heal --all runs every healable session serially under one lock ([#1192](https://github.com/Daily-Nerd/daimon/issues/1192)) ([1b9504c](https://github.com/Daily-Nerd/daimon/commit/1b9504c3b6e82eff892431a13ffe47f248bdf058))
* **heal:** heal.launch starts the detached heal child and heal.child_env forwards the caller's store ([d620d2e](https://github.com/Daily-Nerd/daimon/commit/d620d2e26c859e8d1089ea59c7ea4b274f417608))
* **heal:** plan every healable session in scope over one core ([44e125d](https://github.com/Daily-Nerd/daimon/commit/44e125d1d41a962663c3e2b4217f55421bd7b588))
* **heal:** the heal child runs with the effective configuration under a settings override ([50aa260](https://github.com/Daily-Nerd/daimon/commit/50aa2605724ec9ebe0b8a14a3ab0ddc0f5611c80))
* **render:** word a multi-target heal run, its summary and the busy line ([6547baa](https://github.com/Daily-Nerd/daimon/commit/6547baa9cf768102fa17150eb1a158af952ad459))
* **testing:** sandbox and seeders give a host test a throwaway store ([b6bd622](https://github.com/Daily-Nerd/daimon/commit/b6bd6221493c8a08b18b05a9f319883375e2ac81))
* **testing:** sandbox and seeders give a host test a throwaway store ([#1195](https://github.com/Daily-Nerd/daimon/issues/1195)) ([04ad3b7](https://github.com/Daily-Nerd/daimon/commit/04ad3b70345ab2eef8c75a0b5ec034ea0331799b))


### Documentation

* **api:** the heal child keeps the caller's effective configuration ([78b7372](https://github.com/Daily-Nerd/daimon/commit/78b7372544bd1441a8f6c7beba49db1a6405e71e))

## [0.56.0](https://github.com/Daily-Nerd/daimon/compare/v0.55.0...v0.56.0) (2026-10-15)


### Features

* **api:** export serialize liveness to hosts ([d78170a](https://github.com/Daily-Nerd/daimon/commit/d78170aa30839855a8e0f4ef42b3ec0845fe19d0))
* **api:** export the transcript exclusion codes and the messages a capture reads ([877dfed](https://github.com/Daily-Nerd/daimon/commit/877dfedf00445e59e96432a565745624640ffd06))
* **api:** serialize liveness for hosts, one canonical session key, and a heartbeat lease ([#1191](https://github.com/Daily-Nerd/daimon/issues/1191)) ([fec872d](https://github.com/Daily-Nerd/daimon/commit/fec872d158b9abd23dac3c9c1720766b3081eb4f))
* **ledger:** derive a serialize liveness row for each session ([c12c35d](https://github.com/Daily-Nerd/daimon/commit/c12c35d0eff1e51c74914aa50370b88420fc6296))
* **ledger:** hold the serialize heartbeat until the result line is written ([70eedbd](https://github.com/Daily-Nerd/daimon/commit/70eedbd75584d9e5af58d58d6b37c2570d5180c8))
* **transcript:** name the rows a capture never reads, and export what it does read ([#1185](https://github.com/Daily-Nerd/daimon/issues/1185)) ([f40682a](https://github.com/Daily-Nerd/daimon/commit/f40682a265dc69dacd04414cbf7c7441aee3f75d))
* **transcript:** one predicate names the rows a capture never reads and drops attachments and compaction summaries ([1373190](https://github.com/Daily-Nerd/daimon/commit/1373190bba330fbf8777c84508654b3344c84061))
* **worldcheck:** check() reports why each claim was skipped through an optional list ([f0d6597](https://github.com/Daily-Nerd/daimon/commit/f0d6597b9907bc52845c218dff234d009cd22e98))
* **worldcheck:** every skipped claim also writes worldcheck:&lt;class&gt;:skipped-&lt;reason&gt; to usage.log ([0128f8a](https://github.com/Daily-Nerd/daimon/commit/0128f8a3615a198e1e64cec5fb5151a89a1e5954))
* **worldcheck:** record why a claim was skipped ([#1186](https://github.com/Daily-Nerd/daimon/issues/1186)) ([03de6d5](https://github.com/Daily-Nerd/daimon/commit/03de6d5313ca8044d3a41d20b78e7d020df5641c))


### Bug Fixes

* **hooks:** clear the in-process capture heartbeat when the run ends ([1f06bad](https://github.com/Daily-Nerd/daimon/commit/1f06bad87967d405ca8951c32ba67a1e386c16e4))
* **ledger:** fold Codex session names to one canonical key ([9845f98](https://github.com/Daily-Nerd/daimon/commit/9845f98f7cdbcdca918e0af7c7e19034dd853035))


### Documentation

* **hosts:** name the transcript rows a capture never reads, in English and Spanish ([f78c346](https://github.com/Daily-Nerd/daimon/commit/f78c346238da69b2775cd03a2492a8bc006f0ade))
* **scars:** candidates for the shared exclusion predicate and the attachment row-type rule ([3093a66](https://github.com/Daily-Nerd/daimon/commit/3093a66631771a6737a8a6578972d5593a3f01ad))
* **scars:** usage.log readers keep two-field lines only ([14db46a](https://github.com/Daily-Nerd/daimon/commit/14db46a93c684c1d0473e6dcb4b93e2b47427a2e))

## [0.55.0](https://github.com/Daily-Nerd/daimon/compare/v0.54.0...v0.55.0) (2026-10-12)


### Features

* **cli:** a reader is told when a teammate's quarantine withholds a value ([739931c](https://github.com/Daily-Nerd/daimon/commit/739931c60dc7830ee2962bf3d4627578e32cd8e9))
* **cli:** daimon unforget lifts a forget on every ref that carries its key ([93a3a43](https://github.com/Daily-Nerd/daimon/commit/93a3a43b4209211e3666c9084bc302112c6c0c8e))
* **forget:** a forget leaves a key row every reader folds, judges every step's reach and is lifted by unforget ([#1177](https://github.com/Daily-Nerd/daimon/issues/1177)) ([6f699e2](https://github.com/Daily-Nerd/daimon/commit/6f699e29b6cffb574c2218729a9aa81fe4c4fe79))
* **forget:** a forget writes the id row, the key row and every sibling row in one append ([d48a0c1](https://github.com/Daily-Nerd/daimon/commit/d48a0c183df18b265d2591cb95325497ea5c8d82))
* **forget:** daimon forget --resume finishes every phase for every standing tombstone ([5cc6d0d](https://github.com/Daily-Nerd/daimon/commit/5cc6d0db5f077637af6a54d1ddf2a910c81649ff))
* **forget:** one module runs every phase and reports every unreached step ([eb26dd4](https://github.com/Daily-Nerd/daimon/commit/eb26dd4e40b00a6c88a89fe50451daaeded14781))
* **policy:** fold a teammate's published quarantine rows per id, then per pair ([851095e](https://github.com/Daily-Nerd/daimon/commit/851095e075fa8055ddc8e0a15fee83f74c854b47))
* **store:** one walk reads both team ledgers per author, memoised on their stat ([5a1d7a3](https://github.com/Daily-Nerd/daimon/commit/5a1d7a3dd4d63884a4633a7b449cdc8f29d64bf7))
* **store:** publish a human quarantine as a hash-only row to the team sidecar ([9f20e37](https://github.com/Daily-Nerd/daimon/commit/9f20e37b6d2e2a503e46fc64e96bafbb78352eff))
* **store:** the forgotten stamp, recall fingerprint and census learn the quarantine ledger ([c35df02](https://github.com/Daily-Nerd/daimon/commit/c35df0263bb9a36ce56ea73fdcda4359f8f3fbd0))
* **store:** the key tombstone fold stands apart from the item fold ([ed7fd95](https://github.com/Daily-Nerd/daimon/commit/ed7fd95d73158a4eaa8f552df789b438d65d902f))
* **surfaces:** declare the published team quarantine ledger ([eb69e0e](https://github.com/Daily-Nerd/daimon/commit/eb69e0e3678a76bbc54d5f261b42ba834ff5accd))
* **surfaces:** every forget step is a registry row that returns its own reach ([45c9217](https://github.com/Daily-Nerd/daimon/commit/45c9217b22c7e035022f08f75012ab99267d6121))
* **team:** a human quarantine reaches every teammate as a hash-only row ([#1173](https://github.com/Daily-Nerd/daimon/issues/1173)) ([dbc90db](https://github.com/Daily-Nerd/daimon/commit/dbc90dbe79b261567c764144bc37b711037110f0))
* **teamsync:** flag a published ledger changed by someone other than its owner ([f36d2c1](https://github.com/Daily-Nerd/daimon/commit/f36d2c1212b7f2e41b6cdb7034dcd32336c81102))
* **trust:** `daimon trust republish` re-sends standing quarantines to the team ([acc8142](https://github.com/Daily-Nerd/daimon/commit/acc8142c8b1d439ec584acb2f3335469851787ed))
* **trust:** a human quarantine reaches the team when it turns active or is released ([82b0f4a](https://github.com/Daily-Nerd/daimon/commit/82b0f4ab21a1772e116f3c5937c4ff64b472e334))
* **view:** a teammate's quarantine withholds in every snapshot and every judge ([a891ae3](https://github.com/Daily-Nerd/daimon/commit/a891ae347d735ffba312340f65f866181e39ed45))
* **view:** binding verbs bind through the view, never on a withheld id ([#1170](https://github.com/Daily-Nerd/daimon/issues/1170)) ([d4ad94b](https://github.com/Daily-Nerd/daimon/commit/d4ad94be5c0764ca5ca7b83d1a88f60d72a07b16))
* **view:** every ledger prose printer reads through the view ([#1171](https://github.com/Daily-Nerd/daimon/issues/1171)) ([e5aea9e](https://github.com/Daily-Nerd/daimon/commit/e5aea9ef833e3fe51b52351e0845c94767236c6c))
* **view:** id verbs answer through the view in four bounded tiers ([#1169](https://github.com/Daily-Nerd/daimon/issues/1169)) ([8448938](https://github.com/Daily-Nerd/daimon/commit/844893826fbfc8c9dd67808cbd9cb459b2c37caa))
* **write:** every write exit judges its ledger, a refused admission heals itself ([#1168](https://github.com/Daily-Nerd/daimon/issues/1168)) ([4c77c7f](https://github.com/Daily-Nerd/daimon/commit/4c77c7fd0b7bf9e66779fb0f06443ea2e45c4955))


### Bug Fixes

* **recall:** one index per store and effects-committed recall telemetry ([#1164](https://github.com/Daily-Nerd/daimon/issues/1164)) ([fb1ccd0](https://github.com/Daily-Nerd/daimon/commit/fb1ccd03e42f735568fd1477cea22c71af8956a6))
* **view:** ledger health postures from the registry on every read host ([#1166](https://github.com/Daily-Nerd/daimon/issues/1166)) ([318cb10](https://github.com/Daily-Nerd/daimon/commit/318cb10fedfcaea1ade36e7f43994ed8caea18dc))


### Documentation

* **forget:** the key row, unforget and resume, in English and Spanish ([cbe810c](https://github.com/Daily-Nerd/daimon/commit/cbe810c5e9473e8ba444a142dc32958dfae8f817))

## [0.54.0](https://github.com/Daily-Nerd/daimon/compare/v0.53.0...v0.54.0) (2026-10-08)


### Features

* **clock:** one clock and id source for every ledger stamp ([#1160](https://github.com/Daily-Nerd/daimon/issues/1160)) ([9f319d8](https://github.com/Daily-Nerd/daimon/commit/9f319d87e7692bb75e1d14be30eb9bd6f79d35a0))
* **recall:** judge every row before it is indexed, one judge for recall and the view ([#1163](https://github.com/Daily-Nerd/daimon/issues/1163)) ([8d3370c](https://github.com/Daily-Nerd/daimon/commit/8d3370c787d9ce7492713230978b99a4dfdec522))
* **ui:** viewer activity, ledger, grid, session and biography routes read through the view ([#1158](https://github.com/Daily-Nerd/daimon/issues/1158)) ([76b787f](https://github.com/Daily-Nerd/daimon/commit/76b787f46fffd7c10e275436a7e3aa4840e852f7))
* **ui:** viewer project, checkpoint, history and diff routes read through the view ([#1157](https://github.com/Daily-Nerd/daimon/issues/1157)) ([f8f5f87](https://github.com/Daily-Nerd/daimon/commit/f8f5f878cba654113afdb2f616da4feda819d30b))
* **ui:** viewer routes table, one runner, and one store, project and tenant rule ([#1155](https://github.com/Daily-Nerd/daimon/issues/1155)) ([d466339](https://github.com/Daily-Nerd/daimon/commit/d4663397acd69c887131445439782f513c7c5b83))

## [0.53.0](https://github.com/Daily-Nerd/daimon/compare/v0.52.0...v0.53.0) (2026-10-07)


### Features

* **briefing:** every briefing host reads through the view ([#1151](https://github.com/Daily-Nerd/daimon/issues/1151)) ([ce85c6c](https://github.com/Daily-Nerd/daimon/commit/ce85c6cb7f97200ef09a0e5a18251aaa7f795a83))
* **effects:** read verbs commit usage, stamps and ledger rows after their output ([#1154](https://github.com/Daily-Nerd/daimon/issues/1154)) ([bcf7a5c](https://github.com/Daily-Nerd/daimon/commit/bcf7a5cf4cb49b03ec9868f63861b24156777b96))
* **jsonl:** one append path for every ledger, with a torn-tail heal and a lock ([#1145](https://github.com/Daily-Nerd/daimon/issues/1145)) ([4248586](https://github.com/Daily-Nerd/daimon/commit/4248586069a4cc9e6fb143227c72475993931fd7))
* **ledger:** add daimon ledger repair and the quarantine sidecar ([#1143](https://github.com/Daily-Nerd/daimon/issues/1143)) ([952b623](https://github.com/Daily-Nerd/daimon/commit/952b62377228d2af664496e4ec200498a99d2b3f))
* **status:** report ledger health and forgotten values still on disk ([#1141](https://github.com/Daily-Nerd/daimon/issues/1141)) ([408325a](https://github.com/Daily-Nerd/daimon/commit/408325a879c8f5a71b10db48c4f8420ace100ce3))
* **view:** status --suppressed and projects read through the view, and daimon owns its briefing format ([#1152](https://github.com/Daily-Nerd/daimon/issues/1152)) ([a12b574](https://github.com/Daily-Nerd/daimon/commit/a12b574ae0e8d8f27f8a7f307fddb83ed6aa1be3))
* **view:** the read view, with classify, live and typed withheld results ([#1149](https://github.com/Daily-Nerd/daimon/issues/1149)) ([1ca2b1b](https://github.com/Daily-Nerd/daimon/commit/1ca2b1b4079b78264e2f3a713a39aa0c34c5ca54))


### Bug Fixes

* **briefing:** one allocation model for every briefing host ([#1133](https://github.com/Daily-Nerd/daimon/issues/1133)) ([3619c00](https://github.com/Daily-Nerd/daimon/commit/3619c00b32071c9ac9c13cf03337e508f55bf533))
* **briefing:** show the evidence quote as a bounded span ([#1136](https://github.com/Daily-Nerd/daimon/issues/1136)) ([c49931f](https://github.com/Daily-Nerd/daimon/commit/c49931f3efafa1148b4ea366981b83b71ed04094))
* **decide:** bound every queue headline through one display helper ([#1135](https://github.com/Daily-Nerd/daimon/issues/1135)) ([22805b8](https://github.com/Daily-Nerd/daimon/commit/22805b8d6b0f0145a2bd6cde55225b49a312ffe0))
* **decide:** compose a readable headline for amendment rows ([#1125](https://github.com/Daily-Nerd/daimon/issues/1125)) ([e53b285](https://github.com/Daily-Nerd/daimon/commit/e53b28521ca7db70afcb9590e455daf33f625381))
* **display:** route the remaining hand-copied cuts through one helper ([#1137](https://github.com/Daily-Nerd/daimon/issues/1137)) ([b54cea2](https://github.com/Daily-Nerd/daimon/commit/b54cea2ef023fbd30e115fa58fe8de236a9da798))
* **forget:** extend forget to quarantine records ([#1142](https://github.com/Daily-Nerd/daimon/issues/1142)) ([4eb729a](https://github.com/Daily-Nerd/daimon/commit/4eb729a6f067e3b8dcbb23ec0029bb58f91f53f7))
* **ledger:** scope the dry-run scratch store to the calling context ([#1144](https://github.com/Daily-Nerd/daimon/issues/1144)) ([a417fa4](https://github.com/Daily-Nerd/daimon/commit/a417fa458b6eb4bb61c46e4a84077d311491e097))
* **ledger:** split ledger rows on newline only so forget and migration stop losing rows ([#1139](https://github.com/Daily-Nerd/daimon/issues/1139)) ([2778beb](https://github.com/Daily-Nerd/daimon/commit/2778beb8711c03151bbda6f67f0cd08a8fe2ea4f))
* **loops:** show age and stale marker, add --stale, point briefing notes at it ([#1134](https://github.com/Daily-Nerd/daimon/issues/1134)) ([6f0faee](https://github.com/Daily-Nerd/daimon/commit/6f0faee1666e56fc5828f89ce74fbcc767b89f5a))
* **request:** bound the ask shown as a title and in hook injection ([#1130](https://github.com/Daily-Nerd/daimon/issues/1130)) ([d08dcb4](https://github.com/Daily-Nerd/daimon/commit/d08dcb4ab2c905d458e9ef72d365e3ce329cf4a5))
* **surfaces:** one ledger registry, and policy tombstones survive a bucket migration ([#1140](https://github.com/Daily-Nerd/daimon/issues/1140)) ([0af13b6](https://github.com/Daily-Nerd/daimon/commit/0af13b605f5ca9a6723f96e48391741982a4575b))

## [0.52.0](https://github.com/Daily-Nerd/daimon/compare/v0.51.0...v0.52.0) (2026-10-01)


### Features

* **request:** reply verb for accepted requests ([#1123](https://github.com/Daily-Nerd/daimon/issues/1123)) ([6ea0e5c](https://github.com/Daily-Nerd/daimon/commit/6ea0e5cb4886a64c617249d14e7fd72d33484d35))


### Bug Fixes

* **request:** resolve --to by the short project name ([#1119](https://github.com/Daily-Nerd/daimon/issues/1119)) ([e0406eb](https://github.com/Daily-Nerd/daimon/commit/e0406eb1ef4ce55ea504886a3c70265248c757ae))
* **tests:** freeze the clock in the write-checkpoint carry tests ([#1121](https://github.com/Daily-Nerd/daimon/issues/1121)) ([7b8668e](https://github.com/Daily-Nerd/daimon/commit/7b8668e0329a1c19cb31ff252bc32830effe7a26))

## [0.51.0](https://github.com/Daily-Nerd/daimon/compare/v0.50.0...v0.51.0) (2026-09-25)


### Features

* **trust:** add a human quarantine ledger, write-only ([#1110](https://github.com/Daily-Nerd/daimon/issues/1110)) ([92ca0af](https://github.com/Daily-Nerd/daimon/commit/92ca0af358117b42f2cbea7ac5928d8fcd30061b))
* **trust:** withhold confirmed quarantines on every read path ([#1111](https://github.com/Daily-Nerd/daimon/issues/1111)) ([17af8fa](https://github.com/Daily-Nerd/daimon/commit/17af8fadb1b70c50f6257e336b1d6fb11096c662))


### Bug Fixes

* **recall:** persist worldcheck claim evidence ([#1116](https://github.com/Daily-Nerd/daimon/issues/1116)) ([e663e97](https://github.com/Daily-Nerd/daimon/commit/e663e976456bdd6a13b5637067483d5fae281ac3))
* **render:** group checks table headers by layer, not just ruling id ([#1106](https://github.com/Daily-Nerd/daimon/issues/1106)) ([5ac584b](https://github.com/Daily-Nerd/daimon/commit/5ac584bd0ce86e95f60f829410987422a14ebbb5)), closes [#1105](https://github.com/Daily-Nerd/daimon/issues/1105)
* **research:** pass width and own_slug to _suggest_line so the replay harness runs again ([#1113](https://github.com/Daily-Nerd/daimon/issues/1113)) ([283ae5a](https://github.com/Daily-Nerd/daimon/commit/283ae5ae7f9cc97adc64c26f992c2c593d00b051))
* **rulings:** stop a retired own copy from shadowing an active layer ruling ([#1103](https://github.com/Daily-Nerd/daimon/issues/1103)) ([6a9b58f](https://github.com/Daily-Nerd/daimon/commit/6a9b58fce8862fea82fc467072fb4dfbf92eb6e2)), closes [#1102](https://github.com/Daily-Nerd/daimon/issues/1102)

## [0.50.0](https://github.com/Daily-Nerd/daimon/compare/v0.49.0...v0.50.0) (2026-09-24)


### Features

* **briefing:** render inherited layer rulings before the project's own ([#1098](https://github.com/Daily-Nerd/daimon/issues/1098)) ([946b025](https://github.com/Daily-Nerd/daimon/commit/946b025af85b49b5ff2fccfbffb1180e0c4ba83f))
* **checks:** arm layer checks on every machine and let every command name them ([#1101](https://github.com/Daily-Nerd/daimon/issues/1101)) ([dde07f2](https://github.com/Daily-Nerd/daimon/commit/dde07f20c4e364e1bcbd9ed8cf548e450f4458c1))
* **decide:** make amendment rows judgeable before confirm ([#1088](https://github.com/Daily-Nerd/daimon/issues/1088)) ([de21d2f](https://github.com/Daily-Nerd/daimon/commit/de21d2fe4f8c7c8bb608d462cfb02d24dec089b1))
* **requests:** let a human-ratified sender-side ruling open an ask as kind info ([#1085](https://github.com/Daily-Nerd/daimon/issues/1085)) ([4b7d592](https://github.com/Daily-Nerd/daimon/commit/4b7d592f97ad49842eaadf2a796cbaa8e17570b7))
* **rulings:** name the directories above a project as ruling layers ([#1096](https://github.com/Daily-Nerd/daimon/issues/1096)) ([0d8fdcc](https://github.com/Daily-Nerd/daimon/commit/0d8fdccbd496965457b1c7c0e483ec732501ca48))
* **rulings:** render code-enforced rulings as one compact line in the briefing ([#1091](https://github.com/Daily-Nerd/daimon/issues/1091)) ([30c2132](https://github.com/Daily-Nerd/daimon/commit/30c2132264f8b9ef8d4cae5fa9dfe863fb01b8d2))
* **rulings:** write verbs, ceremony and cap guard learn about layers ([#1099](https://github.com/Daily-Nerd/daimon/issues/1099)) ([709885b](https://github.com/Daily-Nerd/daimon/commit/709885bf713baae1aa3f0ce5f71dfda2b0566c53))


### Bug Fixes

* **requests:** stamp row origin in every composer and fold request list with its policies ([#1084](https://github.com/Daily-Nerd/daimon/issues/1084)) ([3ab2433](https://github.com/Daily-Nerd/daimon/commit/3ab2433a8e8dc1ccee8d4eabfe3f0b88d9568173))
* **rulings:** ratify on an active ruling applies its pending agent revision ([#1097](https://github.com/Daily-Nerd/daimon/issues/1097)) ([dbb563c](https://github.com/Daily-Nerd/daimon/commit/dbb563c4cdb26b8a9e92e6b23efb1123ece6975d))


### Documentation

* **concepts:** document rulings, negative knowledge and requests ([#1100](https://github.com/Daily-Nerd/daimon/issues/1100)) ([8e2508d](https://github.com/Daily-Nerd/daimon/commit/8e2508d4fce6781a2587d0fbaed8ffd57bbd4e89))
* **gemini:** say the upstream transcript_path stub was fixed in v0.21.0 and capture is unverified ([#1081](https://github.com/Daily-Nerd/daimon/issues/1081)) ([3847576](https://github.com/Daily-Nerd/daimon/commit/384757613de13a11875f011ced8991c339c1441c))

## [0.49.0](https://github.com/Daily-Nerd/daimon/compare/v0.48.1...v0.49.0) (2026-09-22)


### Features

* **recall:** record the rank a delivery used and an honest-empty row on every surface ([#1075](https://github.com/Daily-Nerd/daimon/issues/1075)) ([9c58559](https://github.com/Daily-Nerd/daimon/commit/9c5855913ae4872b3bd5683c9f394229bed81041))


### Bug Fixes

* **llm:** stop the claude-cli preset from poisoning Claude Code's MCP cache ([#1078](https://github.com/Daily-Nerd/daimon/issues/1078)) ([cc0177f](https://github.com/Daily-Nerd/daimon/commit/cc0177fa3e8f5caa3469955bbbce1d57f7b440b8))
* **mcp:** say in daimon_recall rows when an item is resolved, superseded or contradicted ([#1080](https://github.com/Daily-Nerd/daimon/issues/1080)) ([7ce0dde](https://github.com/Daily-Nerd/daimon/commit/7ce0ddef0bd8094af30e82737a03deb5b271ee25))

## [0.48.1](https://github.com/Daily-Nerd/daimon/compare/v0.48.0...v0.48.1) (2026-09-19)


### Bug Fixes

* **why:** honor teammates' forget tombstones on the item and the source window ([#1074](https://github.com/Daily-Nerd/daimon/issues/1074)) ([ae685ec](https://github.com/Daily-Nerd/daimon/commit/ae685ec263bab4b8c7b914dbf2ecf6d75689e37a))


### Documentation

* **readme:** add a badge row and install callouts, tighten the prose ([#1071](https://github.com/Daily-Nerd/daimon/issues/1071)) ([c10b1aa](https://github.com/Daily-Nerd/daimon/commit/c10b1aad2086d61b4b94415709ed7f873e38d21f))

## [0.48.0](https://github.com/Daily-Nerd/daimon/compare/v0.47.1...v0.48.0) (2026-09-18)


### Features

* **recall:** name the recall tool the way each host lists it in the prompt hint ([#1069](https://github.com/Daily-Nerd/daimon/issues/1069)) ([6517f6e](https://github.com/Daily-Nerd/daimon/commit/6517f6ecf97325828f2f101809e5a5f796cbdadf))
* **recall:** show delivery calls and follow-through in daimon stats ([#1061](https://github.com/Daily-Nerd/daimon/issues/1061)) ([f281fce](https://github.com/Daily-Nerd/daimon/commit/f281fce1eb193bf0eba3b48610f43606d4840d1e))


### Bug Fixes

* **provenance:** register Kimi as a provenance host so its checkpoints resolve ([#1067](https://github.com/Daily-Nerd/daimon/issues/1067)) ([cd84ec2](https://github.com/Daily-Nerd/daimon/commit/cd84ec2d7fc9d631054242545b8b93bc7e3aaa78))
* **recall:** record an empty pull as one telemetry row, not silence ([#1059](https://github.com/Daily-Nerd/daimon/issues/1059)) ([e51e894](https://github.com/Daily-Nerd/daimon/commit/e51e894627d7e719702a84b37049ee5c4c95afc8))
* **recall:** tier invalidated rows below live and superseded ones on suggest ([#1068](https://github.com/Daily-Nerd/daimon/issues/1068)) ([0de6a31](https://github.com/Daily-Nerd/daimon/commit/0de6a3111c680cb83cb21e2f4ba9f6f218769995))
* **why:** withhold the --source window when the project holds a forget tombstone ([#1066](https://github.com/Daily-Nerd/daimon/issues/1066)) ([19562e7](https://github.com/Daily-Nerd/daimon/commit/19562e76ff67426b4b2b014290066016b58a92e7))

## [0.47.1](https://github.com/Daily-Nerd/daimon/compare/v0.47.0...v0.47.1) (2026-09-18)


### Bug Fixes

* **recall:** record daimon_recall MCP pulls with via and session telemetry ([#1054](https://github.com/Daily-Nerd/daimon/issues/1054)) ([94a6445](https://github.com/Daily-Nerd/daimon/commit/94a6445d25fbebfeb0a63b0ca83244b63ea6bce9))
* **recall:** tier suggest results live before superseded, like search ([#1056](https://github.com/Daily-Nerd/daimon/issues/1056)) ([23e12d3](https://github.com/Daily-Nerd/daimon/commit/23e12d325eae28ca3843500bd5e66be6683f0fb9))

## [0.47.0](https://github.com/Daily-Nerd/daimon/compare/v0.46.0...v0.47.0) (2026-09-17)


### Features

* **hooks:** action-recall on Claude Code moves from unsupported to record-only ([#1051](https://github.com/Daily-Nerd/daimon/issues/1051)) ([689f6b4](https://github.com/Daily-Nerd/daimon/commit/689f6b4518774a89ae857da202d0f1aeaa01140b))
* **recall:** prompt-time recall injection on Codex ([#1047](https://github.com/Daily-Nerd/daimon/issues/1047)) ([c140f85](https://github.com/Daily-Nerd/daimon/commit/c140f85b8d4c5ebc87a1c0cbbf3a904acc3ba3bf))
* **recall:** record the injecting session on delivery rows ([#1048](https://github.com/Daily-Nerd/daimon/issues/1048)) ([a12898c](https://github.com/Daily-Nerd/daimon/commit/a12898c063b6ad31cf6a6ada87cf833ca264bac1))


### Bug Fixes

* **briefing:** cap the rendered briefing by bytes so the host never spills it ([#1050](https://github.com/Daily-Nerd/daimon/issues/1050)) ([7a936f3](https://github.com/Daily-Nerd/daimon/commit/7a936f3ce69577996bba6e4308aab4f95114392e))
* **hooks:** audit and remove the MCP wrapper on Codex and Kimi like every other installed file ([#1052](https://github.com/Daily-Nerd/daimon/issues/1052)) ([95b951b](https://github.com/Daily-Nerd/daimon/commit/95b951bb4819bdb9773ff6b39e504513bd0e68cf))

## [0.46.0](https://github.com/Daily-Nerd/daimon/compare/v0.45.0...v0.46.0) (2026-09-15)


### Features

* **carry:** raise the default carry cap from 8 to 24 ([#1039](https://github.com/Daily-Nerd/daimon/issues/1039)) ([00107ed](https://github.com/Daily-Nerd/daimon/commit/00107edf1333d4d836dffa01315c1ac79d9ce9c1))
* **cli:** read the checkpoint chain with diff and blame ([#1025](https://github.com/Daily-Nerd/daimon/issues/1025)) ([6f5b99c](https://github.com/Daily-Nerd/daimon/commit/6f5b99cb1cbb03876a46951f7c4eeee3ba23f334))
* **hooks:** key recall on the shell command before an action ([#1033](https://github.com/Daily-Nerd/daimon/issues/1033)) ([69da0db](https://github.com/Daily-Nerd/daimon/commit/69da0db5dc8bf421f7831fbaedf2684117d3e50a))
* **recall:** name the MCP tool in the recall hint and register the server on every host ([#1041](https://github.com/Daily-Nerd/daimon/issues/1041)) ([3468f45](https://github.com/Daily-Nerd/daimon/commit/3468f45d95d88a8c3a693e4d7764ab1f8b48b383))
* **recall:** widen the lead recall slot to 320 characters ([#1032](https://github.com/Daily-Nerd/daimon/issues/1032)) ([af7a248](https://github.com/Daily-Nerd/daimon/commit/af7a2481c676b0427caf8c227737ba38747a71f5))
* **requests:** accept a per-act author on the in-process ui writer path ([#1028](https://github.com/Daily-Nerd/daimon/issues/1028)) ([d65fbf6](https://github.com/Daily-Nerd/daimon/commit/d65fbf6a06d807140a87d97a2da12a28cff24a88))
* **serializer:** demote a stitched quote from verbatim and report the stitching rate ([#1024](https://github.com/Daily-Nerd/daimon/issues/1024)) ([6877ae8](https://github.com/Daily-Nerd/daimon/commit/6877ae859e1b04f1ee300d85207fc4be3e8a21ed))


### Bug Fixes

* **briefing:** select the session's own decisions before carried ones ([#1037](https://github.com/Daily-Nerd/daimon/issues/1037)) ([fdee040](https://github.com/Daily-Nerd/daimon/commit/fdee0407952b9120e723f2ce57dde6f85945b41f))
* **requests:** keep a done request done under a duplicate verdict row ([#1027](https://github.com/Daily-Nerd/daimon/issues/1027)) ([d23e965](https://github.com/Daily-Nerd/daimon/commit/d23e965f69ff086c85f240aeb1d92b53c975a1a6))
* **team:** refuse an unconsented --apply-forget before sync, audit suppressed-present, show armed state ([#1022](https://github.com/Daily-Nerd/daimon/issues/1022)) ([ba6a6e2](https://github.com/Daily-Nerd/daimon/commit/ba6a6e2c91a3a42f30310de24820c869f44e2de7))

## [0.45.0](https://github.com/Daily-Nerd/daimon/compare/v0.44.0...v0.45.0) (2026-09-12)


### Features

* **briefing:** render a stale carried item as unverified, not its stored tag ([#1019](https://github.com/Daily-Nerd/daimon/issues/1019)) ([7d158e4](https://github.com/Daily-Nerd/daimon/commit/7d158e42346e05f8971ffc1ee05948f8aa8c8a8e))
* **cli:** unify rich rendering for hooks and skill lifecycle commands ([#1020](https://github.com/Daily-Nerd/daimon/issues/1020)) ([e580141](https://github.com/Daily-Nerd/daimon/commit/e5801418f4a6b90af0f57ff54f00577f96aab442))
* **recall:** measure delivered match scores ([#1013](https://github.com/Daily-Nerd/daimon/issues/1013)) ([930f67a](https://github.com/Daily-Nerd/daimon/commit/930f67ad1273902c614100c5368e06813a7fd9c0))


### Bug Fixes

* **cli:** require human terminal for lifecycle verdicts ([#1015](https://github.com/Daily-Nerd/daimon/issues/1015)) ([4736da4](https://github.com/Daily-Nerd/daimon/commit/4736da4a447702a7efe7fc52028fd891fedc87ba))
* **recall:** persist item_id in recall-inject delivery telemetry ([#1018](https://github.com/Daily-Nerd/daimon/issues/1018)) ([d68e5f2](https://github.com/Daily-Nerd/daimon/commit/d68e5f2dd89f5081899166cddc5437b531ab94d9))

## [0.44.0](https://github.com/Daily-Nerd/daimon/compare/v0.43.0...v0.44.0) (2026-09-11)


### Features

* **hooks:** detect the hosts on this machine and wire them in one command ([#1004](https://github.com/Daily-Nerd/daimon/issues/1004)) ([11e4b81](https://github.com/Daily-Nerd/daimon/commit/11e4b818dfdd20164510c7e320f93135c797bb61))
* **inspector:** retain preceding tool context ([#1011](https://github.com/Daily-Nerd/daimon/issues/1011)) ([61a8514](https://github.com/Daily-Nerd/daimon/commit/61a851496b31a52b98cbe5f79a17cf320ccba711)), closes [#1010](https://github.com/Daily-Nerd/daimon/issues/1010)
* **skill:** audit the installed skill for drift, the way hooks status does ([#1007](https://github.com/Daily-Nerd/daimon/issues/1007)) ([a566fce](https://github.com/Daily-Nerd/daimon/commit/a566fce91fa2761b7246c92680e1700a64a87bd7))


### Bug Fixes

* **carry:** a resolved item inherits its identity onto a native twin only on a strong restatement ([#995](https://github.com/Daily-Nerd/daimon/issues/995)) ([179b094](https://github.com/Daily-Nerd/daimon/commit/179b094294e32bf9cc62c8fd8f5e962bdab7f363))
* kimi hooks no longer inject the briefing into print-mode runs ([d777f56](https://github.com/Daily-Nerd/daimon/commit/d777f560d5032f87d83bbd01edf7a09dd01be5b2))
* kimi hooks no longer inject the briefing into print-mode runs ([#1002](https://github.com/Daily-Nerd/daimon/issues/1002)) ([d777f56](https://github.com/Daily-Nerd/daimon/commit/d777f560d5032f87d83bbd01edf7a09dd01be5b2))
* **refutations:** a malformed anchors or evidence row is skipped, and ruling list reports an unresolved ledger instead of a traceback ([#997](https://github.com/Daily-Nerd/daimon/issues/997)) ([6626f99](https://github.com/Daily-Nerd/daimon/commit/6626f99ebfe0728c6622e2d107323a486619a2a7))
* **skill:** install ships daimon-end to every directory-form host ([#1003](https://github.com/Daily-Nerd/daimon/issues/1003)) ([6dd5a2c](https://github.com/Daily-Nerd/daimon/commit/6dd5a2cfd5bfd811f242c0edaebe13edfe6aea37))
* **skill:** the audit and the installer agree on who serves a host ([#1009](https://github.com/Daily-Nerd/daimon/issues/1009)) ([72e5719](https://github.com/Daily-Nerd/daimon/commit/72e5719c72c8217836ae487f05e024d23c12e3d9))
* **team:** the Teammates section withholds what the reader resolved, before the cap ([#996](https://github.com/Daily-Nerd/daimon/issues/996)) ([d60560f](https://github.com/Daily-Nerd/daimon/commit/d60560fc2fd5f0f4951d9c76dd87c502836f4da5))

## [0.43.0](https://github.com/Daily-Nerd/daimon/compare/v0.42.0...v0.43.0) (2026-09-10)


### Features

* **gates:** a gate reports its margin and an all-exempt quote check says it proved nothing ([#960](https://github.com/Daily-Nerd/daimon/issues/960)) ([71b16d0](https://github.com/Daily-Nerd/daimon/commit/71b16d011c2b610d19717f1ca3245b9f8156ec51))
* **hosts:** Kimi Code adapter, briefing through UserPromptSubmit, Stop and SessionEnd capture, wire.jsonl transcripts ([#988](https://github.com/Daily-Nerd/daimon/issues/988)) ([#994](https://github.com/Daily-Nerd/daimon/issues/994)) ([729a150](https://github.com/Daily-Nerd/daimon/commit/729a1504ef16aeafca17069feaa91ef123682477))
* **requests:** a human-ratified ruling can let an agent accept a work ask ([#961](https://github.com/Daily-Nerd/daimon/issues/961) slice 4) ([#993](https://github.com/Daily-Nerd/daimon/issues/993)) ([e71ca40](https://github.com/Daily-Nerd/daimon/commit/e71ca40fec6e04316a8ce07180958925d044862c))
* **requests:** an agent may accept an info ask, and an info ask leaves the human decision queue ([#986](https://github.com/Daily-Nerd/daimon/issues/986)) ([657c106](https://github.com/Daily-Nerd/daimon/commit/657c106de02ca39c782fdcc92fae18e12d3fb224))
* **requests:** assign an approval-requirement kind at request open ([#972](https://github.com/Daily-Nerd/daimon/issues/972)) ([636a1b7](https://github.com/Daily-Nerd/daimon/commit/636a1b7769b58531983c585990818181432c5a1b))
* **requests:** render the approval-requirement kind on every request surface ([#982](https://github.com/Daily-Nerd/daimon/issues/982)) ([d2881bd](https://github.com/Daily-Nerd/daimon/commit/d2881bd43c43d350127f450833e414bcea6bf9f9))


### Bug Fixes

* **briefing:** the pinned rulings reader tells an unreadable ledger from an empty one ([#971](https://github.com/Daily-Nerd/daimon/issues/971)) ([8d66b44](https://github.com/Daily-Nerd/daimon/commit/8d66b441bbb98db53f6d586f025af7fcaeb0a7fd))
* **carry:** a session's own provisional checkpoint never corroborates its reconstruction ([#985](https://github.com/Daily-Nerd/daimon/issues/985)) ([9af0f0e](https://github.com/Daily-Nerd/daimon/commit/9af0f0e407866b6b123d71ca699ad44457206e83))
* **requests:** an agent's completion claim on an unaccepted work ask stays pending instead of clearing the human queue ([#984](https://github.com/Daily-Nerd/daimon/issues/984)) ([a5b34a1](https://github.com/Daily-Nerd/daimon/commit/a5b34a1931a79dd4c065546a45e0455ac17a9337))
* **store:** a bucket written before 0.42.0 from a symlinked or nested path can be migrated to the resolved bucket, and status says when one exists ([#967](https://github.com/Daily-Nerd/daimon/issues/967)) ([48eb704](https://github.com/Daily-Nerd/daimon/commit/48eb7047e3c39e557212b3a0aebf34e7f4df7018))


### Documentation

* **configuration:** document eight undocumented env vars ([#966](https://github.com/Daily-Nerd/daimon/issues/966)) ([fcb489f](https://github.com/Daily-Nerd/daimon/commit/fcb489f7ed494faeb8e480728b9ab826f0ff8100))
* **website:** give every page its own description, fix the social card and add robots.txt ([#979](https://github.com/Daily-Nerd/daimon/issues/979)) ([0b22f8b](https://github.com/Daily-Nerd/daimon/commit/0b22f8bb2136f6855d43571d2baf2ccc992c1f3e))

## [0.42.0](https://github.com/Daily-Nerd/daimon/compare/v0.41.1...v0.42.0) (2026-09-07)


### Features

* **checks:** a human can see what is armed, what mode it gets, and whether it ever fired ([#956](https://github.com/Daily-Nerd/daimon/issues/956)) ([5670466](https://github.com/Daily-Nerd/daimon/commit/5670466685014e4b4aca16d851f0845a2a12d758))
* **checks:** an armed check runs under a budget and a human can try one first ([#952](https://github.com/Daily-Nerd/daimon/issues/952)) ([a2511e5](https://github.com/Daily-Nerd/daimon/commit/a2511e539f91be0f54409871d1f2680d966d9a01))
* **checks:** the firing log is capped in place and every reader names the window it covers ([#958](https://github.com/Daily-Nerd/daimon/issues/958)) ([c9de616](https://github.com/Daily-Nerd/daimon/commit/c9de616f32c1aebdff421ef19dd9ad83309bfdd5))
* **hooks:** a matching shell action runs its armed checks before it executes ([#953](https://github.com/Daily-Nerd/daimon/issues/953)) ([763bbe9](https://github.com/Daily-Nerd/daimon/commit/763bbe9d0f952ba3cd9ae266c644d32784eb4ffb))
* **rulings:** a ruling carries a check that only a human can arm ([#949](https://github.com/Daily-Nerd/daimon/issues/949)) ([4961aa2](https://github.com/Daily-Nerd/daimon/commit/4961aa2577813a4cdce0f61804b610f3bd2af91a))


### Bug Fixes

* **config:** the library and the CLI route a project path to one bucket ([#951](https://github.com/Daily-Nerd/daimon/issues/951)) ([8ad0202](https://github.com/Daily-Nerd/daimon/commit/8ad0202001b3de8a40964be8d25e63176435f8de))
* **store:** every public store entry point resolves a project path the way the ledgers do ([#957](https://github.com/Daily-Nerd/daimon/issues/957)) ([cd0a836](https://github.com/Daily-Nerd/daimon/commit/cd0a836a511098ca76da4b4a48ded7e9cba156df))


### Documentation

* **hosts:** docs/hosts points at the maintained site pages instead of copying them ([#959](https://github.com/Daily-Nerd/daimon/issues/959)) ([cf7dc34](https://github.com/Daily-Nerd/daimon/commit/cf7dc3461aac7bb8f53979cb4443a76d6e4a3f5a))

## [0.41.1](https://github.com/Daily-Nerd/daimon/compare/v0.41.0...v0.41.1) (2026-09-05)


### Bug Fixes

* **team:** a foreign tombstone apply names the surfaces it cannot reach ([#945](https://github.com/Daily-Nerd/daimon/issues/945)) ([0333026](https://github.com/Daily-Nerd/daimon/commit/03330264243fe76eb5d7c69a2392fb5ae7b2adf7))

## [0.41.0](https://github.com/Daily-Nerd/daimon/compare/v0.40.0...v0.41.0) (2026-09-05)


### Features

* **serializer:** serialize outcomes reach a container host's captured stream ([#941](https://github.com/Daily-Nerd/daimon/issues/941)) ([53643d9](https://github.com/Daily-Nerd/daimon/commit/53643d9c2588c3166ea88df86d6c8e203d2bab8d))


### Bug Fixes

* **status:** a running heal repair reads as in flight, not as retry-exhausted ([#937](https://github.com/Daily-Nerd/daimon/issues/937)) ([5a013e2](https://github.com/Daily-Nerd/daimon/commit/5a013e245fc28d247a817ad3203a170087a1d257))


### Documentation

* **rulings:** say where a change to the pinned host surface becomes visible ([#942](https://github.com/Daily-Nerd/daimon/issues/942)) ([27878c0](https://github.com/Daily-Nerd/daimon/commit/27878c002c4e68e62498f271363d62baedeb1730))

## [0.40.0](https://github.com/Daily-Nerd/daimon/compare/v0.39.0...v0.40.0) (2026-09-05)


### Features

* **refutations:** add a receipt evidence kind ([#930](https://github.com/Daily-Nerd/daimon/issues/930)) ([cb0fbd7](https://github.com/Daily-Nerd/daimon/commit/cb0fbd7740e368eb27cdd239e4bdb384377c62fd))
* **rulings:** pin the in-process ratify and listing functions as a host surface ([#931](https://github.com/Daily-Nerd/daimon/issues/931)) ([a777341](https://github.com/Daily-Nerd/daimon/commit/a777341ef443be05c1d779ab2e91b5f9cf6c4fa2))


### Bug Fixes

* **heal:** a session with an older checkpoint whose re-capture failed is visible to heal and status ([#932](https://github.com/Daily-Nerd/daimon/issues/932)) ([ddc4f5c](https://github.com/Daily-Nerd/daimon/commit/ddc4f5cf137be0ddd2c32bfb2db9ebf906385fc0))

## [0.39.0](https://github.com/Daily-Nerd/daimon/compare/v0.38.1...v0.39.0) (2026-09-05)


### Features

* **brief:** one line counts the decisions waiting on you, here and elsewhere ([#917](https://github.com/Daily-Nerd/daimon/issues/917)) ([a772420](https://github.com/Daily-Nerd/daimon/commit/a7724202f069000fe7fd23c41a32e84fc89723a5))
* **cli:** daimon slug &lt;path&gt; prints the checkpoint directory name ([#914](https://github.com/Daily-Nerd/daimon/issues/914)) ([396299f](https://github.com/Daily-Nerd/daimon/commit/396299f393f1720c4071018c2ad77eb2c92b3eca))
* **transcript:** a host-declared speaker line in content fills said_by when the delimiter is configured ([#926](https://github.com/Daily-Nerd/daimon/issues/926)) ([b94005a](https://github.com/Daily-Nerd/daimon/commit/b94005acb9f62e54648a9bde5add7781ad6c0421))


### Bug Fixes

* **cli:** the refutation and amendment cap refusals name where the overflow belongs ([#921](https://github.com/Daily-Nerd/daimon/issues/921)) ([980fa2e](https://github.com/Daily-Nerd/daimon/commit/980fa2e18ad6c7ff2f0a5e19f93526c330ff10ca))
* **cli:** the request cap refusal names where the overflow belongs ([#918](https://github.com/Daily-Nerd/daimon/issues/918)) ([d4b2a6a](https://github.com/Daily-Nerd/daimon/commit/d4b2a6af109a6ab8c1a6c895a60c508543efe35c))
* **hooks:** the session-end hook follows a continued-in pointer to the child transcript ([#924](https://github.com/Daily-Nerd/daimon/issues/924)) ([fcc120b](https://github.com/Daily-Nerd/daimon/commit/fcc120b1bd4f8c62d6c74a4ec49ede64c1db733a))
* **recall:** a human resolution demotes a superseded item harder than a model link ([#908](https://github.com/Daily-Nerd/daimon/issues/908)) ([54f2d66](https://github.com/Daily-Nerd/daimon/commit/54f2d6661237be880384da3629704613a40a4a0e))
* **stats:** the receipt probe reports what it did instead of leaving no trace ([#922](https://github.com/Daily-Nerd/daimon/issues/922)) ([5a9a0d8](https://github.com/Daily-Nerd/daimon/commit/5a9a0d8e9bd1339f3ccd324ef4ecc2d98a6ec2de))


### Documentation

* cite the Agent Memory Atlas reading, strong half and weak half together ([#910](https://github.com/Daily-Nerd/daimon/issues/910)) ([30a46af](https://github.com/Daily-Nerd/daimon/commit/30a46afdc8cbc6aaa2e08dabad9d6b6335f2260a))

## [0.38.1](https://github.com/Daily-Nerd/daimon/compare/v0.38.0...v0.38.1) (2026-09-02)


### Bug Fixes

* **skill:** the session-end skill closes every store it opens, not only loops ([#905](https://github.com/Daily-Nerd/daimon/issues/905)) ([6681c17](https://github.com/Daily-Nerd/daimon/commit/6681c17e07e96df458b7f4230ce548de0ca7a295))

## [0.38.0](https://github.com/Daily-Nerd/daimon/compare/v0.37.1...v0.38.0) (2026-09-02)


### Features

* **config:** tenant-scoped mode refuses caller-chosen scope and takes a host allowlist ([#900](https://github.com/Daily-Nerd/daimon/issues/900)) ([7719912](https://github.com/Daily-Nerd/daimon/commit/7719912abc44908fbc08a68505f2f5622ce8f91a))
* **decide:** list every project's queue behind a flag, with routed commands ([#901](https://github.com/Daily-Nerd/daimon/issues/901)) ([1c68bfc](https://github.com/Daily-Nerd/daimon/commit/1c68bfcd6fe0a4134ed11472eb700e89bc8e61a8))
* **serializer:** fill stated_by from a host-declared session speaker ([#897](https://github.com/Daily-Nerd/daimon/issues/897)) ([b0ad12e](https://github.com/Daily-Nerd/daimon/commit/b0ad12e5ca6d87ce5d67afd724fc5841a281b4f3))


### Bug Fixes

* **cli:** the handoff refusal names where the content belongs ([#903](https://github.com/Daily-Nerd/daimon/issues/903)) ([6c748e3](https://github.com/Daily-Nerd/daimon/commit/6c748e35d15133ada7609698edd2ca01af6d60f1))
* **recall:** let an item name whose statement it records ([#892](https://github.com/Daily-Nerd/daimon/issues/892)) ([b512e7e](https://github.com/Daily-Nerd/daimon/commit/b512e7edfd07e2f7f626261220d5061e572d00ac))
* **recall:** name the origin project on a cross-scope hit ([#891](https://github.com/Daily-Nerd/daimon/issues/891)) ([a242614](https://github.com/Daily-Nerd/daimon/commit/a242614c255a42dd97c01bda928c1a6f19d0a023))
* **requests:** give the recipient its own attention filter ([#886](https://github.com/Daily-Nerd/daimon/issues/886)) ([e2c1e4d](https://github.com/Daily-Nerd/daimon/commit/e2c1e4ddd284971bfa2be702f9452c5da23b96cf))
* **requests:** join a verdict recorded from a third project directory ([#898](https://github.com/Daily-Nerd/daimon/issues/898)) ([4a46505](https://github.com/Daily-Nerd/daimon/commit/4a465053013121fb2db785042931b1e615db0171))
* **serializer:** derive stated_by from the transcript's per-message speaker ([#894](https://github.com/Daily-Nerd/daimon/issues/894)) ([bde49b7](https://github.com/Daily-Nerd/daimon/commit/bde49b7a0f0e5d783878fc7f49c8adce300b7eda))


### Documentation

* **store:** state project_slug's real rule and drop the parity claim ([#888](https://github.com/Daily-Nerd/daimon/issues/888)) ([7480b82](https://github.com/Daily-Nerd/daimon/commit/7480b820866a22e2f9db873ef4ab3aaada679f79))

## [0.37.1](https://github.com/Daily-Nerd/daimon/compare/v0.37.0...v0.37.1) (2026-08-31)


### Bug Fixes

* **cli:** report a ruling or refutation whose record vanishes before its render ([#863](https://github.com/Daily-Nerd/daimon/issues/863)) ([137975c](https://github.com/Daily-Nerd/daimon/commit/137975ca42f82e8d1cbd4d06277f649b88ed2a1f))
* **recall:** a cured item now says it survived a contradiction ([#868](https://github.com/Daily-Nerd/daimon/issues/868)) ([c2a3a29](https://github.com/Daily-Nerd/daimon/commit/c2a3a29044c2ae1dc72c8133205b14c30792af7e))
* **recall:** record which writer produced superseded_by ([#867](https://github.com/Daily-Nerd/daimon/issues/867)) ([8f27b9a](https://github.com/Daily-Nerd/daimon/commit/8f27b9a145217db3db4e56dc3fa1b7ce7a6d56e6))

## [0.37.0](https://github.com/Daily-Nerd/daimon/compare/v0.36.0...v0.37.0) (2026-08-30)


### Features

* **recall:** let a later confirmation clear invalidated_by ([#845](https://github.com/Daily-Nerd/daimon/issues/845)) ([e22bfb9](https://github.com/Daily-Nerd/daimon/commit/e22bfb93c6e424d19ed5100aca0db430669341e8))
* **scoring:** publish the effective_weight computation on daimon why ([#844](https://github.com/Daily-Nerd/daimon/issues/844)) ([01e6ed7](https://github.com/Daily-Nerd/daimon/commit/01e6ed71fb4a3dbb32598b46792727956e05b72d))


### Bug Fixes

* **request:** revise survives its record vanishing between two reads ([#858](https://github.com/Daily-Nerd/daimon/issues/858)) ([6c8074e](https://github.com/Daily-Nerd/daimon/commit/6c8074eab10257253926f27a5ef4748aaed22b0b))
* **status:** warn about the global fallback only when the opt-in is active ([#841](https://github.com/Daily-Nerd/daimon/issues/841)) ([be3f9ff](https://github.com/Daily-Nerd/daimon/commit/be3f9ffd1d0efacb1bee33634f1ac9aa94ca44a4))

## [0.36.0](https://github.com/Daily-Nerd/daimon/compare/v0.35.0...v0.36.0) (2026-08-30)


### Features

* **recall:** honor invalidated_by in suggest, search ranking and the CLI markers ([#838](https://github.com/Daily-Nerd/daimon/issues/838)) ([2abf0c4](https://github.com/Daily-Nerd/daimon/commit/2abf0c472434a55c814a690fdd23127b4e432e3f))
* **recall:** populate items.invalidated_by from worldcheck contradiction evidence ([#836](https://github.com/Daily-Nerd/daimon/issues/836)) ([0fc657c](https://github.com/Daily-Nerd/daimon/commit/0fc657c41fa8c50399bf4ae427b59ae201f6244a))
* **schema:** published machine-readable checkpoint schema from one declarative field table ([#828](https://github.com/Daily-Nerd/daimon/issues/828)) ([8a16b27](https://github.com/Daily-Nerd/daimon/commit/8a16b272b7977684d7f0eb51949ef4e2c5bc80b9))
* **serializer:** record cross-message and cross-role quote stitching on the verification receipt ([#831](https://github.com/Daily-Nerd/daimon/issues/831)) ([cb5c184](https://github.com/Daily-Nerd/daimon/commit/cb5c184c621c7ec5784bb9081806d4c0a3ca074e))


### Bug Fixes

* **cli:** carry the previous checkpoint forward on the write-checkpoint path ([#812](https://github.com/Daily-Nerd/daimon/issues/812)) ([84093b6](https://github.com/Daily-Nerd/daimon/commit/84093b6f3a478e0f8e733038e67edc46532dfe4a))
* **hooks:** skip a serialize spawn when one is already in flight for that transcript ([#814](https://github.com/Daily-Nerd/daimon/issues/814)) ([bb3d2dd](https://github.com/Daily-Nerd/daimon/commit/bb3d2dd02c22e1653bc384bbd216abe723c28812))
* **store:** treat a pointer holding valid non-object JSON as absent ([#818](https://github.com/Daily-Nerd/daimon/issues/818)) ([6eedfe6](https://github.com/Daily-Nerd/daimon/commit/6eedfe69f80fde18c7dc6bf1df66c3b81f6d1c16))
* **worldcheck:** count the aggregate stats once per item, not per claim ([#832](https://github.com/Daily-Nerd/daimon/issues/832)) ([16b9876](https://github.com/Daily-Nerd/daimon/commit/16b98765548ff4806eacbbf2a690a396ba606a39))
* **worldcheck:** roll up per-item aggregates by outcome precedence ([#834](https://github.com/Daily-Nerd/daimon/issues/834)) ([8e383de](https://github.com/Daily-Nerd/daimon/commit/8e383deba5439d9be1fcade5375bc623865c4d6d))


### Documentation

* **architecture:** document the current runtime ([#809](https://github.com/Daily-Nerd/daimon/issues/809)) ([8489aa7](https://github.com/Daily-Nerd/daimon/commit/8489aa780d0b444f9131562196e178c7a77da373))

## [0.35.0](https://github.com/Daily-Nerd/daimon/compare/v0.34.0...v0.35.0) (2026-08-29)


### Features

* **decide:** add the human decision queue, scoped to this project ([#775](https://github.com/Daily-Nerd/daimon/issues/775)) ([8cdbede](https://github.com/Daily-Nerd/daimon/commit/8cdbede503438ccefb96d27767027273df44b221))
* **decide:** count what waits in other projects, never their text ([#777](https://github.com/Daily-Nerd/daimon/issues/777)) ([21628d8](https://github.com/Daily-Nerd/daimon/commit/21628d8ff3b002c8e43e3184f7d55da1483f0e63))
* **requests:** deliver a verdict back to the sender at its next turn boundary ([#807](https://github.com/Daily-Nerd/daimon/issues/807)) ([20813c2](https://github.com/Daily-Nerd/daimon/commit/20813c216a18692ede3c7944c07edbb0a5df597c))
* **requests:** ledger layer for live request delivery ([#757](https://github.com/Daily-Nerd/daimon/issues/757)) ([79f8a0e](https://github.com/Daily-Nerd/daimon/commit/79f8a0eb96a22282049279ac81b38c7419285b15))
* **requests:** live request delivery at the next turn boundary ([#759](https://github.com/Daily-Nerd/daimon/issues/759)) ([db8d786](https://github.com/Daily-Nerd/daimon/commit/db8d786b58dd9605858fe35f6f55d8d0fed6a682))


### Bug Fixes

* **anchor:** refuse to attach to a checkpoint this project does not own ([#790](https://github.com/Daily-Nerd/daimon/issues/790)) ([29cfdc0](https://github.com/Daily-Nerd/daimon/commit/29cfdc05bfe095c0e1f2c474d34480b2dce33628))
* **brief:** decide the global fallback before the read, not after it ([#788](https://github.com/Daily-Nerd/daimon/issues/788)) ([13b0d02](https://github.com/Daily-Nerd/daimon/commit/13b0d023a9f260c81830413a79231bff0d5869fc))
* **briefing:** rename the sender-side request panel heading ([#765](https://github.com/Daily-Nerd/daimon/issues/765)) ([c6c9782](https://github.com/Daily-Nerd/daimon/commit/c6c978204fec3deea23aaee93ba2237f1ecd0ab4))
* **briefing:** stop the session-start injection at the project boundary ([#785](https://github.com/Daily-Nerd/daimon/issues/785)) ([19450c5](https://github.com/Daily-Nerd/daimon/commit/19450c5e58ab8969a65d03de84c1ea1ef8c509dd))
* **echo:** recognise the module and timeout invocation forms ([#780](https://github.com/Daily-Nerd/daimon/issues/780)) ([42724d4](https://github.com/Daily-Nerd/daimon/commit/42724d41fb2a438ee818814d36dfe531869a47f4))
* **echo:** stop reading a markdown code span as a command substitution ([#782](https://github.com/Daily-Nerd/daimon/issues/782)) ([bed62c7](https://github.com/Daily-Nerd/daimon/commit/bed62c7d9d969145edcde882179771a6a9bc8702))
* **receipts:** report only on a checkpoint this project may claim ([#792](https://github.com/Daily-Nerd/daimon/issues/792)) ([7f6daee](https://github.com/Daily-Nerd/daimon/commit/7f6daee0f3bccb1b1dacd310eca3e144a6afaeba))
* **request:** fold the sender lane in request list, like the panels already do ([#799](https://github.com/Daily-Nerd/daimon/issues/799)) ([e56c7b5](https://github.com/Daily-Nerd/daimon/commit/e56c7b517a77df4d8200c164e28808e21dd5546d))
* **requests:** a verdict after a revise now gets its own first look ([#804](https://github.com/Daily-Nerd/daimon/issues/804)) ([9c1c564](https://github.com/Daily-Nerd/daimon/commit/9c1c56468c976e1727ea05595e2d433020232e7d))
* **requests:** the live nudge now names the ask its cap withheld ([#802](https://github.com/Daily-Nerd/daimon/issues/802)) ([edd61a5](https://github.com/Daily-Nerd/daimon/commit/edd61a59d4bcc8f0aca8e4f23d009de53906eea4))
* **ui:** stop nulling the fields the producer actually writes ([#797](https://github.com/Daily-Nerd/daimon/issues/797)) ([05b9c47](https://github.com/Daily-Nerd/daimon/commit/05b9c47ff403c3049bb12dccc836d96adddbadcf))


### Documentation

* **config:** describe the request verbs without the excluded term ([#762](https://github.com/Daily-Nerd/daimon/issues/762)) ([0304bf1](https://github.com/Daily-Nerd/daimon/commit/0304bf1e9942eecbc97e38eb5f082c209c12759d))
* **echo:** record the multiline prose trade at the pattern ([#786](https://github.com/Daily-Nerd/daimon/issues/786)) ([dc33a1c](https://github.com/Daily-Nerd/daimon/commit/dc33a1c57934621934ae1042e13604a282474516))
* **reference:** name the request section for what the reader wants to do ([#770](https://github.com/Daily-Nerd/daimon/issues/770)) ([c25e126](https://github.com/Daily-Nerd/daimon/commit/c25e12663ba1d4287c576e6a401350bcbd36e57d))
* **reference:** restate the request and relation verbs in plain terms ([#763](https://github.com/Daily-Nerd/daimon/issues/763)) ([4d6eba7](https://github.com/Daily-Nerd/daimon/commit/4d6eba71d26d82da8710e406ff53eb4be9a0c0a7))

## [0.34.0](https://github.com/Daily-Nerd/daimon/compare/v0.33.0...v0.34.0) (2026-08-26)


### Features

* **cli:** help epilog points to docs and issue tracker ([#737](https://github.com/Daily-Nerd/daimon/issues/737)) ([e069831](https://github.com/Daily-Nerd/daimon/commit/e0698313334023d0eb0c12dcf771d3a520b89406))
* **serializer:** retries carry the failure diagnostic back to the model ([#744](https://github.com/Daily-Nerd/daimon/issues/744)) ([84e6a59](https://github.com/Daily-Nerd/daimon/commit/84e6a5973eb4835f6023d8ad4c80afafc1c589bb))
* **skill:** daimon-end surfaces the handoff decision ([#734](https://github.com/Daily-Nerd/daimon/issues/734)) ([629d8a6](https://github.com/Daily-Nerd/daimon/commit/629d8a6d7c9f39857dbfb39416d483af7b5aefa2))


### Bug Fixes

* **cli:** brief renders the handoff baton when the project has no checkpoint ([#741](https://github.com/Daily-Nerd/daimon/issues/741)) ([113230c](https://github.com/Daily-Nerd/daimon/commit/113230c557fa56672a625920617022cffae6b5d6))
* **config:** silent misconfiguration reads as healthy across rescue, configure, and the capture gate ([#753](https://github.com/Daily-Nerd/daimon/issues/753)) ([488b13b](https://github.com/Daily-Nerd/daimon/commit/488b13b347769942d4f79209e724cbdfcf781297))
* **serializer:** stats classifies starved rescues and gates rescue effectiveness ([#745](https://github.com/Daily-Nerd/daimon/issues/745)) ([91c6631](https://github.com/Daily-Nerd/daimon/commit/91c66318d6ae6b47f714d3d1b102c659e939c96b))


### Documentation

* state the single-live-checkpoint working-set trade ([#739](https://github.com/Daily-Nerd/daimon/issues/739)) ([7d89c18](https://github.com/Daily-Nerd/daimon/commit/7d89c18d39615dabcd74b31ba9e783b70a4b047e))

## [0.33.0](https://github.com/Daily-Nerd/daimon/compare/v0.32.1...v0.33.0) (2026-08-25)


### Features

* **cli:** status reports a waiting handoff baton ([#730](https://github.com/Daily-Nerd/daimon/issues/730)) ([45bd653](https://github.com/Daily-Nerd/daimon/commit/45bd653e874f60edc024d235a71148a6b7dc0d71))


### Bug Fixes

* **inspector:** why answers recall-surfaced ids through an index fallback ([#729](https://github.com/Daily-Nerd/daimon/issues/729)) ([161543e](https://github.com/Daily-Nerd/daimon/commit/161543e659dbe845c21b5d3df5e1769ab0572c51))
* **relations:** contradiction fold catches item-level cycles ([#727](https://github.com/Daily-Nerd/daimon/issues/727)) ([ebf185e](https://github.com/Daily-Nerd/daimon/commit/ebf185e613cadb0d918618e66f996c8f7db7958c))

## [0.32.1](https://github.com/Daily-Nerd/daimon/compare/v0.32.0...v0.32.1) (2026-08-24)


### Bug Fixes

* **serializer:** strip model-supplied carried_from and first_seen ([#726](https://github.com/Daily-Nerd/daimon/issues/726)) ([cfcce84](https://github.com/Daily-Nerd/daimon/commit/cfcce848191eebaefb74e1e105a8447bc8590e28))
* **serializer:** strip model-supplied item ids; id is code-owned ([#724](https://github.com/Daily-Nerd/daimon/issues/724)) ([18d7b58](https://github.com/Daily-Nerd/daimon/commit/18d7b58dbde2772631c6030e68174cdd852cfa96))


### Documentation

* **site:** Spanish mirror for the cross-project request docs ([#722](https://github.com/Daily-Nerd/daimon/issues/722)) ([a8964ad](https://github.com/Daily-Nerd/daimon/commit/a8964ad6f635c4f440f0a2f0b41862feb9feccda))

## [0.32.0](https://github.com/Daily-Nerd/daimon/compare/v0.31.0...v0.32.0) (2026-08-22)


### Features

* **briefing:** cross-project request inbox and panel — PR 2 of [#694](https://github.com/Daily-Nerd/daimon/issues/694) ([#714](https://github.com/Daily-Nerd/daimon/issues/714)) ([db76fd9](https://github.com/Daily-Nerd/daimon/commit/db76fd9ab3656c662574bd0679a09b0ea2c40160))
* **briefing:** request return path closes the cross-project arc — PR 3 of [#694](https://github.com/Daily-Nerd/daimon/issues/694) ([#716](https://github.com/Daily-Nerd/daimon/issues/716)) ([e4b28e9](https://github.com/Daily-Nerd/daimon/commit/e4b28e9a3e0286803b0952d62d3da806989459bf))
* **render:** ledger record headers style their spans apart ([#711](https://github.com/Daily-Nerd/daimon/issues/711)) ([b3cdfb7](https://github.com/Daily-Nerd/daimon/commit/b3cdfb7ca93d890ce039c47775e1a9b77f881840))
* **render:** lifecycle and report verbs route through render.py ([#712](https://github.com/Daily-Nerd/daimon/issues/712)) ([7f2f16e](https://github.com/Daily-Nerd/daimon/commit/7f2f16eb74f226a61e726171e11c8274dcd86b04))
* **render:** route ledger verb output through render.py ([#710](https://github.com/Daily-Nerd/daimon/issues/710)) ([359ebda](https://github.com/Daily-Nerd/daimon/commit/359ebda09ba318282591a86ab1804b0c7a83e5d9))
* **store:** cross-project requests object — PR 1 of [#694](https://github.com/Daily-Nerd/daimon/issues/694) ([#713](https://github.com/Daily-Nerd/daimon/issues/713)) ([cfab76d](https://github.com/Daily-Nerd/daimon/commit/cfab76dc96399d75b56a9cf7dd095eb007803e58))


### Bug Fixes

* **cli:** forget never counts a ruling hit as an item hit ([#717](https://github.com/Daily-Nerd/daimon/issues/717)) ([c8120dc](https://github.com/Daily-Nerd/daimon/commit/c8120dc527fddd9d32c78731881238f132020478))


### Documentation

* **blog:** publish the 0.31.0 ship-log ([#705](https://github.com/Daily-Nerd/daimon/issues/705)) ([7262dff](https://github.com/Daily-Nerd/daimon/commit/7262dff9b4e52eb7db7fade075b26dd60a3e7202))
* **site:** document the cross-project request family ([#721](https://github.com/Daily-Nerd/daimon/issues/721)) ([08068cd](https://github.com/Daily-Nerd/daimon/commit/08068cd6db2c7ca1238795e585088f5d740da8cf))

## [0.31.0](https://github.com/Daily-Nerd/daimon/compare/v0.30.2...v0.31.0) (2026-08-15)


### Features

* **briefing:** pinned rulings reach every context surface, with the echo loop closed ([#702](https://github.com/Daily-Nerd/daimon/issues/702)) ([f61f10c](https://github.com/Daily-Nerd/daimon/commit/f61f10c9eed0cc1da1830579c75a79d5a400175e))
* **refutations:** pinned rulings, the ledger's positive polarity with a human-only activation ceremony ([#700](https://github.com/Daily-Nerd/daimon/issues/700)) ([9272070](https://github.com/Daily-Nerd/daimon/commit/9272070c7ce8b33f5d6315b86b66f813ad88c7c5))

## [0.30.2](https://github.com/Daily-Nerd/daimon/compare/v0.30.1...v0.30.2) (2026-08-15)


### Bug Fixes

* **cli:** forget by value reaches every declared plaintext field of the refutation ledger ([#699](https://github.com/Daily-Nerd/daimon/issues/699)) ([6f09b93](https://github.com/Daily-Nerd/daimon/commit/6f09b9317743dd80243011cf66626633cb6eee35))


### Documentation

* correct amendments docstring contrasts and restructure daimon-end skill ([#696](https://github.com/Daily-Nerd/daimon/issues/696)) ([26a1a49](https://github.com/Daily-Nerd/daimon/commit/26a1a49c65677f3367dc384e0dd592654f5e5383))

## [0.30.1](https://github.com/Daily-Nerd/daimon/compare/v0.30.0...v0.30.1) (2026-08-15)


### Bug Fixes

* **serializer:** strip model-supplied pinned; the flag is code-owned ([#690](https://github.com/Daily-Nerd/daimon/issues/690)) ([4c81e2b](https://github.com/Daily-Nerd/daimon/commit/4c81e2b27b03403301e5b0f77eea4c7b2e31e30d))


### Documentation

* **site:** reference pages for the viewer and the relations verbs ([#686](https://github.com/Daily-Nerd/daimon/issues/686)) ([9d22658](https://github.com/Daily-Nerd/daimon/commit/9d22658642fc8770519352f88f69c77df3fe4db7))

## [0.30.0](https://github.com/Daily-Nerd/daimon/compare/v0.29.0...v0.30.0) (2026-08-13)


### Features

* **cli:** relations adjudication verbs for the typed relation ledger ([#680](https://github.com/Daily-Nerd/daimon/issues/680)) ([be87378](https://github.com/Daily-Nerd/daimon/commit/be87378aae738f6ab2a2b24719e77826590b39f1))
* **cli:** rich rendering for relations list and show ([1fc6de8](https://github.com/Daily-Nerd/daimon/commit/1fc6de84e236befa327879f7424be7bf6aec1d00)), closes [#678](https://github.com/Daily-Nerd/daimon/issues/678)
* **relations:** typed relation ledger in shadow mode ([#679](https://github.com/Daily-Nerd/daimon/issues/679)) ([2e803a0](https://github.com/Daily-Nerd/daimon/commit/2e803a0c069b93d5d4264d8305c4ee94a5f8b875))
* **store:** declare the human event-source set and instrument reverify ([#669](https://github.com/Daily-Nerd/daimon/issues/669)) ([45559a1](https://github.com/Daily-Nerd/daimon/commit/45559a1bfdc330618f01ea4f4c0ce6ad72a8b112))
* **store:** stamp the project directory name on checkpoints at write time ([#673](https://github.com/Daily-Nerd/daimon/issues/673)) ([bfd4cb9](https://github.com/Daily-Nerd/daimon/commit/bfd4cb9a88c73389dbcb5e94466e46ed7695d5e7))
* **ui:** history lane renders confirmed relations inside the entry page ([#682](https://github.com/Daily-Nerd/daimon/issues/682)) ([8b75f2f](https://github.com/Daily-Nerd/daimon/commit/8b75f2f5ca8511173e43c2d8ea443689b3a90909))
* **ui:** ledger screen and session page for the viewer ([#675](https://github.com/Daily-Nerd/daimon/issues/675)) ([589a9d2](https://github.com/Daily-Nerd/daimon/commit/589a9d2e8494685f953cb9bcef3c99e50a65b4ac))
* **ui:** local read-only viewer with search-as-recall and why detail ([#671](https://github.com/Daily-Nerd/daimon/issues/671)) ([d5f8628](https://github.com/Daily-Nerd/daimon/commit/d5f862874753970f977931a34932c729c1e0439d))
* **ui:** print view sets one checkpoint as a printed record ([#677](https://github.com/Daily-Nerd/daimon/issues/677)) ([44f6f7a](https://github.com/Daily-Nerd/daimon/commit/44f6f7aaade093093d9c53f9fd7e6dbc4af85cd0))
* **ui:** refutations lane, ladder-anchored diff, and check strip for the viewer ([#676](https://github.com/Daily-Nerd/daimon/issues/676)) ([23d1e60](https://github.com/Daily-Nerd/daimon/commit/23d1e60420f491cbc3c79df6e6e33501c8d0e0bf))


### Bug Fixes

* **llm:** let the fallback rescue an unparseable response ([#666](https://github.com/Daily-Nerd/daimon/issues/666)) ([e78527c](https://github.com/Daily-Nerd/daimon/commit/e78527cf42255ba1a441e6ba58b2859fd5c6c688)), closes [#663](https://github.com/Daily-Nerd/daimon/issues/663)
* **privacy:** fold compatibility forms before the scrub looks at them ([#661](https://github.com/Daily-Nerd/daimon/issues/661)) ([a5f3a64](https://github.com/Daily-Nerd/daimon/commit/a5f3a642360e8495552067e916c56e63fc2e316b))
* **receipts:** name the real reason a checkpoint is unsigned ([#654](https://github.com/Daily-Nerd/daimon/issues/654)) ([5d0910f](https://github.com/Daily-Nerd/daimon/commit/5d0910f986317e17dab80bde7356ac93614ba2cc))
* **serializer:** restate the extraction contract after the transcript ([#665](https://github.com/Daily-Nerd/daimon/issues/665)) ([dd7b748](https://github.com/Daily-Nerd/daimon/commit/dd7b7483a4fff742d6e2d05d306c34d3db2c49ae)), closes [#664](https://github.com/Daily-Nerd/daimon/issues/664)


### Documentation

* **blog:** publish the 0.29.0 ship-log ([#657](https://github.com/Daily-Nerd/daimon/issues/657)) ([765bac0](https://github.com/Daily-Nerd/daimon/commit/765bac0c5133b8d7cb75ff6f55c1805514cd0e25))

## [0.29.0](https://github.com/Daily-Nerd/daimon/compare/v0.28.0...v0.29.0) (2026-08-08)


### Features

* **refutations:** add evidence-cited negative knowledge ledger ([#575](https://github.com/Daily-Nerd/daimon/issues/575)) ([9fc303e](https://github.com/Daily-Nerd/daimon/commit/9fc303e87b53d9ac71f1b4891f298f86126349eb)), closes [#573](https://github.com/Daily-Nerd/daimon/issues/573) [#576](https://github.com/Daily-Nerd/daimon/issues/576) [#578](https://github.com/Daily-Nerd/daimon/issues/578) [#579](https://github.com/Daily-Nerd/daimon/issues/579) [#645](https://github.com/Daily-Nerd/daimon/issues/645) [#646](https://github.com/Daily-Nerd/daimon/issues/646) [#647](https://github.com/Daily-Nerd/daimon/issues/647)


### Bug Fixes

* **ledger:** resolve Codex rollout stems to the spawned session id ([#642](https://github.com/Daily-Nerd/daimon/issues/642)) ([053e20b](https://github.com/Daily-Nerd/daimon/commit/053e20b9db9ed03c10fe09323594d686f1a6ed98))
* **skill:** move the plugin skills where hosts look, and teach daimon why ([#649](https://github.com/Daily-Nerd/daimon/issues/649)) ([c151741](https://github.com/Daily-Nerd/daimon/commit/c151741e19e35d03c3952d36944199c67154dbf6))


### Documentation

* **reference:** add a claims page with re-run methods ([#641](https://github.com/Daily-Nerd/daimon/issues/641)) ([b8945cb](https://github.com/Daily-Nerd/daimon/commit/b8945cb2f085b1f6b0df2079df4ce7fadc8a5ab1))
* regroup the CLI reference by user intent and drop adjudication wording ([#638](https://github.com/Daily-Nerd/daimon/issues/638)) ([e27dec9](https://github.com/Daily-Nerd/daimon/commit/e27dec935037a4632e5551e7c9f22994e0ba0061))
* **website:** name the reader's problem before the first proof claim ([#636](https://github.com/Daily-Nerd/daimon/issues/636)) ([3d5cacf](https://github.com/Daily-Nerd/daimon/commit/3d5cacf3819dced64d022ee729d8881a8a0f9c76))

## [0.28.0](https://github.com/Daily-Nerd/daimon/compare/v0.27.0...v0.28.0) (2026-08-08)


### Features

* **website:** show-the-receipts landing rework ([#627](https://github.com/Daily-Nerd/daimon/issues/627)) ([2c35964](https://github.com/Daily-Nerd/daimon/commit/2c359644d435765fad06b227f114113a0277a2f5))


### Bug Fixes

* **surfaces:** stop persisting item text under logs/*.log ([#632](https://github.com/Daily-Nerd/daimon/issues/632)) ([1fe3674](https://github.com/Daily-Nerd/daimon/commit/1fe3674b1174bd00bf6489c5f71562e223f04171))


### Documentation

* publish downgrade-rate baseline, fix stale Codex/Windsurf status, docs accuracy wave ([#625](https://github.com/Daily-Nerd/daimon/issues/625)) ([0b92140](https://github.com/Daily-Nerd/daimon/commit/0b921406348fd38f64ef2a65a5d8df42fd4bc579))
* state the quote check's real matching contract ([#630](https://github.com/Daily-Nerd/daimon/issues/630)) ([d73cadd](https://github.com/Daily-Nerd/daimon/commit/d73caddd0af7323fabfb1a15a6f58c138d5064d1))

## [0.27.0](https://github.com/Daily-Nerd/daimon/compare/v0.26.0...v0.27.0) (2026-08-07)


### Features

* **audit:** read-only tombstone residue audit — daimon audit privacy ([#602](https://github.com/Daily-Nerd/daimon/issues/602)) ([cb96945](https://github.com/Daily-Nerd/daimon/commit/cb96945e5d2888fc32004a038afda31e47f1f711))
* **cli:** add trust inspector ([#597](https://github.com/Daily-Nerd/daimon/issues/597)) ([7624c3f](https://github.com/Daily-Nerd/daimon/commit/7624c3fc688514fad67873664bb4e89d7531e447)), closes [#502](https://github.com/Daily-Nerd/daimon/issues/502)
* **cli:** warn when handoff supersedes an unconsumed baton ([#572](https://github.com/Daily-Nerd/daimon/issues/572)) ([417d13d](https://github.com/Daily-Nerd/daimon/commit/417d13d8035bf2281b906896ac5f7f4376c9e640))
* **hooks:** make Codex SessionEnd the primary capture event ([#589](https://github.com/Daily-Nerd/daimon/issues/589)) ([742f587](https://github.com/Daily-Nerd/daimon/commit/742f587b97b1bd40a968c5b7292551edd3757b15))
* **research:** run-attributed merge-fidelity instrument ([#569](https://github.com/Daily-Nerd/daimon/issues/569)) ([284c208](https://github.com/Daily-Nerd/daimon/commit/284c2088829573069d375b33a7b41889eb14e845))
* **store:** surface registry — new stores must declare a delete strategy ([#606](https://github.com/Daily-Nerd/daimon/issues/606)) ([a9069b0](https://github.com/Daily-Nerd/daimon/commit/a9069b06e4fd1442b8425a8ece45f0a70b3036c8))
* **team:** propagate forget tombstones, suppressing by default ([#611](https://github.com/Daily-Nerd/daimon/issues/611)) ([fd14885](https://github.com/Daily-Nerd/daimon/commit/fd148858d392f7c9170fb4502fd24f8a8f97fa11))
* **trust:** add durable quote provenance ([#595](https://github.com/Daily-Nerd/daimon/issues/595)) ([1bbd4db](https://github.com/Daily-Nerd/daimon/commit/1bbd4db3382faaa1faa446eaa5fbc844c7d8a814)), closes [#594](https://github.com/Daily-Nerd/daimon/issues/594)
* **website:** landing page polish — 4-size type scale, spacing grid, CTA targets ([#615](https://github.com/Daily-Nerd/daimon/issues/615)) ([abbfe08](https://github.com/Daily-Nerd/daimon/commit/abbfe080ee993a8300f75390b89a00c10d837c9b))


### Bug Fixes

* **forget:** reach every plaintext surface the project owns ([#584](https://github.com/Daily-Nerd/daimon/issues/584)) ([5ecc9b7](https://github.com/Daily-Nerd/daimon/commit/5ecc9b75eccec64b6e56b9a4ed059f28b286e1bf))
* **forget:** reach quote/scene/links/topic fields and redact the event ledger ([#603](https://github.com/Daily-Nerd/daimon/issues/603)) ([739a366](https://github.com/Daily-Nerd/daimon/commit/739a366fa15775081ac0574fe110d9148b2c20c8))
* **serializer:** stop feeding daimon's own output to the extractor ([#582](https://github.com/Daily-Nerd/daimon/issues/582)) ([25a8139](https://github.com/Daily-Nerd/daimon/commit/25a8139c71a16db1351cad4ded412841fa356524))
* **serializer:** thread the capture clock into quote verification stamps ([#610](https://github.com/Daily-Nerd/daimon/issues/610)) ([e9fdf41](https://github.com/Daily-Nerd/daimon/commit/e9fdf41556412c885f9c2b593b779ac569f81b80))
* **store:** bring the serializer crash log inside the deletion contract ([#605](https://github.com/Daily-Nerd/daimon/issues/605)) ([#617](https://github.com/Daily-Nerd/daimon/issues/617)) ([c7e95d0](https://github.com/Daily-Nerd/daimon/commit/c7e95d0ee2d2e6c91ddd8d5f8f40bf9da547b365))
* **team:** forget scrubs the author's own team-mirror copies ([#608](https://github.com/Daily-Nerd/daimon/issues/608)) ([ecb7bb1](https://github.com/Daily-Nerd/daimon/commit/ecb7bb104d7dbdbfc4f676e39d3ca9672982542f))
* **transcript:** parse Codex 0.147.0 item_completed rollout events ([#623](https://github.com/Daily-Nerd/daimon/issues/623)) ([4222243](https://github.com/Daily-Nerd/daimon/commit/4222243e40352691b957d6e3242b5aed25e8c851))
* **transcript:** recognise daimon invoked through a shell wrapper ([#590](https://github.com/Daily-Nerd/daimon/issues/590)) ([8ddbda2](https://github.com/Daily-Nerd/daimon/commit/8ddbda2bd4e7f4e1bdf59eaed90dd29d7e0f1808))
* **windsurf:** bring the adapter's own transcript store inside the deletion contract ([#609](https://github.com/Daily-Nerd/daimon/issues/609)) ([1bcf685](https://github.com/Daily-Nerd/daimon/commit/1bcf68540b2682daad0dc0851570147922703a1c))


### Documentation

* **research:** correct the linearity reading and the subject-rail zero ([#588](https://github.com/Daily-Nerd/daimon/issues/588)) ([a721460](https://github.com/Daily-Nerd/daimon/commit/a72146051b7c296b21cc3b9c6f3cf15dbff3e36b))
* **scars:** candidate — residue tests must not enumerate via the scrubber's own walk ([#621](https://github.com/Daily-Nerd/daimon/issues/621)) ([ecf1995](https://github.com/Daily-Nerd/daimon/commit/ecf19950fc646e144e1a5d6bab939ad63bd4ba83))

## [0.26.0](https://github.com/Daily-Nerd/daimon/compare/v0.25.0...v0.26.0) (2026-08-04)


### Features

* **brief:** render the HANDOFF baton as a rich panel ([#567](https://github.com/Daily-Nerd/daimon/issues/567)) ([af8e969](https://github.com/Daily-Nerd/daimon/commit/af8e96974931a82273b648526bd789d84d4363c0))
* **serializer:** report which predicate rejected a checkpoint ([#558](https://github.com/Daily-Nerd/daimon/issues/558)) ([75a67c9](https://github.com/Daily-Nerd/daimon/commit/75a67c93e3e5fa7912c9ffb3f451079f82309522))
* **status:** report Claude Code plugin staleness ([#559](https://github.com/Daily-Nerd/daimon/issues/559)) ([05d1103](https://github.com/Daily-Nerd/daimon/commit/05d11030cb9f13341a371a7ee425bef9716656b7))


### Bug Fixes

* **brief:** clear serialize heartbeat when the run ends ([#565](https://github.com/Daily-Nerd/daimon/issues/565)) ([4b77f79](https://github.com/Daily-Nerd/daimon/commit/4b77f79bc962bb5cceaaf4854a6095efa9431b88))
* **serializer:** guarantee the validation resample a minimum budget ([#556](https://github.com/Daily-Nerd/daimon/issues/556)) ([0415d41](https://github.com/Daily-Nerd/daimon/commit/0415d41391bdcdce11087154cda280d1a7dbb777))
* **stats:** say when agent credit became recordable ([#563](https://github.com/Daily-Nerd/daimon/issues/563)) ([66c6c58](https://github.com/Daily-Nerd/daimon/commit/66c6c5874970e9eb424b85a23f7f5fb3611d44d7))

## [0.25.0](https://github.com/Daily-Nerd/daimon/compare/v0.24.0...v0.25.0) (2026-08-04)


### ⚠ BREAKING CHANGES

* **llm:** a `claude` binary present on PATH is no longer adopted implicitly as the command backend. Serializing sends the full session transcript to the configured CLI, so that CLI must now be named: set `DAIMON_LLM_COMMAND` to the invocation that should receive it, or set `DAIMON_LLM_BACKEND=claude-cli` to opt into the built-in zero-config preset. Installs that already set either variable are unaffected. The two configurations that previously resolved a command from PATH alone were `auto` installs with no API key and the litellm rescue path; both now fail with an error naming the remedy instead of using a binary nobody chose.

### Bug Fixes

* **brief:** say when a serialize is in flight instead of silently briefing one session behind ([#542](https://github.com/Daily-Nerd/daimon/issues/542)) ([09e67d6](https://github.com/Daily-Nerd/daimon/commit/09e67d613ae8f270aad71d3c0e0123ab801bb3fc))
* **hooks:** the orphan sweep must not spawn a serialize that is already running ([#548](https://github.com/Daily-Nerd/daimon/issues/548)) ([1a57dc6](https://github.com/Daily-Nerd/daimon/commit/1a57dc659d9b266ad6d992f18ebca6e7955b3f7f))
* **llm:** a claude on PATH is no longer adopted implicitly as the command backend ([#552](https://github.com/Daily-Nerd/daimon/issues/552)) ([a161239](https://github.com/Daily-Nerd/daimon/commit/a1612397e67226987cb6f55fa737701179af8167))
* **llm:** deadline expiry logs as budget expiry, not backend failure ([#539](https://github.com/Daily-Nerd/daimon/issues/539)) ([9a281e8](https://github.com/Daily-Nerd/daimon/commit/9a281e89cd51edebfb81b5a7a18412771784cbfe))
* **llm:** give a command backend a rescue path by splitting DAIMON_LLM_COMMAND's overload ([#547](https://github.com/Daily-Nerd/daimon/issues/547)) ([856cc9c](https://github.com/Daily-Nerd/daimon/commit/856cc9c48056a047dc967616cc7070f6b52695d4))
* **llm:** PATH presence is not consent — name the CLI that receives the transcript ([#549](https://github.com/Daily-Nerd/daimon/issues/549)) ([0f1cbd6](https://github.com/Daily-Nerd/daimon/commit/0f1cbd6ce5bd7ee4ed5832468baf90b75cf8fae0))
* **release:** version the PATH-consent change as breaking, not as a patch ([#551](https://github.com/Daily-Nerd/daimon/issues/551)) ([0d3d1a8](https://github.com/Daily-Nerd/daimon/commit/0d3d1a8b673c1319ef5f3947bbf0669c6c4a7744))

## [0.24.0](https://github.com/Daily-Nerd/daimon/compare/v0.23.0...v0.24.0) (2026-08-03)


### Features

* **cli:** daimon handoff — an authored baton that leads the next briefing ([#524](https://github.com/Daily-Nerd/daimon/issues/524)) ([877f9f5](https://github.com/Daily-Nerd/daimon/commit/877f9f55512ae1945cc1700897c522dfa466b362))
* **cli:** record audit-quotes usage ([#506](https://github.com/Daily-Nerd/daimon/issues/506)) ([d473e01](https://github.com/Daily-Nerd/daimon/commit/d473e0141203c277f6358f830013b3fa4d70c19a))
* **llm:** stream litellm-backend responses so the timeout guards the connection, not the completion length ([#538](https://github.com/Daily-Nerd/daimon/issues/538)) ([247bbc4](https://github.com/Daily-Nerd/daimon/commit/247bbc45321a490494f4eff5801186e10c842fd8))
* **serializer:** decisions carry their because — stated reasoning rides the item ([#528](https://github.com/Daily-Nerd/daimon/issues/528)) ([3e5133e](https://github.com/Daily-Nerd/daimon/commit/3e5133ead749291cc0d5e13bd01b2f08d970e584))
* **serializer:** stamp extraction_version on checkpoints and surface generations in stats ([#520](https://github.com/Daily-Nerd/daimon/issues/520)) ([d8a9ac3](https://github.com/Daily-Nerd/daimon/commit/d8a9ac37f2aa39cf7727df53bcf1a34976bacf86))
* **worldcheck:** render confirmed items as ground, not only contradicted ones as quicksand ([#526](https://github.com/Daily-Nerd/daimon/issues/526)) ([2557671](https://github.com/Daily-Nerd/daimon/commit/255767139bf571ce9248f1d33eed13f72bf69aaa))


### Bug Fixes

* **cli:** audit-quotes verifies carried quotes against their origin transcript ([#508](https://github.com/Daily-Nerd/daimon/issues/508)) ([40b47e9](https://github.com/Daily-Nerd/daimon/commit/40b47e9ed02c3d34c3f31063a66e215b5c0826d0))
* **cli:** write-checkpoint downgrades unverifiable verbatim to inferred ([#515](https://github.com/Daily-Nerd/daimon/issues/515)) ([f68933e](https://github.com/Daily-Nerd/daimon/commit/f68933e8fd81ba8958a2ec741ea7d2981a49ef7c))
* **redact:** route status log tails through redact_text and contain anchor paths ([#519](https://github.com/Daily-Nerd/daimon/issues/519)) ([7b839df](https://github.com/Daily-Nerd/daimon/commit/7b839dfd4df6a3da8f041f879ebad32ffac25cda))
* **serializer:** tool output of daimon's own commands is not a witness ([#518](https://github.com/Daily-Nerd/daimon/issues/518)) ([7d1054a](https://github.com/Daily-Nerd/daimon/commit/7d1054a61cc25c69c6c516186e0168c426f9a9a0))
* **serializer:** treat a redaction marker as a fragment boundary, not as text to delete ([#509](https://github.com/Daily-Nerd/daimon/issues/509)) ([d93f531](https://github.com/Daily-Nerd/daimon/commit/d93f53129fef4bb66da3af0de4a8740cfc5f0199))


### Documentation

* **site:** CLI reference page and the undocumented briefing annotations ([#530](https://github.com/Daily-Nerd/daimon/issues/530)) ([3025ee3](https://github.com/Daily-Nerd/daimon/commit/3025ee3edecd1958e9e9181fe607a5b1a30309bf))

## [0.23.0](https://github.com/Daily-Nerd/daimon/compare/v0.22.1...v0.23.0) (2026-08-01)


### Features

* **briefing:** render pending agent claims, credit resolutions by source, teach the verbs ([#486](https://github.com/Daily-Nerd/daimon/issues/486)) ([ca27d5d](https://github.com/Daily-Nerd/daimon/commit/ca27d5d80c65bd001923b7fd4d5bdf3e51502f69))
* **cli:** agent-initiated resolve — evidence-gated claim that never withholds ([#482](https://github.com/Daily-Nerd/daimon/issues/482)) ([c07c291](https://github.com/Daily-Nerd/daimon/commit/c07c2914d1c9a18de4a484e91ff5ed3ae765ff4b))
* **cli:** loop handles — ids inline and a daimon loops listing ([#481](https://github.com/Daily-Nerd/daimon/issues/481)) ([30744e6](https://github.com/Daily-Nerd/daimon/commit/30744e69bf29df5d17bcdaccdf291d6d89af55d4))
* **provenance:** stamp the served model from the LLM response ([#460](https://github.com/Daily-Nerd/daimon/issues/460)) ([7ceb422](https://github.com/Daily-Nerd/daimon/commit/7ceb422fba2b60a13fa92e055ef0f8d5330855f4))
* **research:** general replay A/B instrument for recall-scoring hypotheses — [#470](https://github.com/Daily-Nerd/daimon/issues/470) measured and refuted ([#472](https://github.com/Daily-Nerd/daimon/issues/472)) ([114a2fa](https://github.com/Daily-Nerd/daimon/commit/114a2fac305f21a2345c9a55b675c96749701518))
* **research:** stance-gate recall variant — [#483](https://github.com/Daily-Nerd/daimon/issues/483) measured and refuted ([#484](https://github.com/Daily-Nerd/daimon/issues/484)) ([f6a83d1](https://github.com/Daily-Nerd/daimon/commit/f6a83d12b3bf39d73ff6e7f6243c05f52ca70eb7))
* **serializer:** verify pending agent resolve claims against the transcript ([#485](https://github.com/Daily-Nerd/daimon/issues/485)) ([81eea67](https://github.com/Daily-Nerd/daimon/commit/81eea67daea0f0a7d387bc2adc481e9d0dae2919))
* **worldcheck:** receipt-validity spot-check class — sampled vitni verification of origin receipts ([#467](https://github.com/Daily-Nerd/daimon/issues/467)) ([4d18129](https://github.com/Daily-Nerd/daimon/commit/4d18129389715a7ffc75c3e968ccaebcd87b7fe6))


### Bug Fixes

* **bench:** verify the served model — run-pinned receipts, producer-verified cache ([#463](https://github.com/Daily-Nerd/daimon/issues/463)) ([54b67f8](https://github.com/Daily-Nerd/daimon/commit/54b67f8f4751a6ee19d7078b6acaaf2d88422cc7))
* **briefing:** cut inside the sections when they overflow the budget ([#493](https://github.com/Daily-Nerd/daimon/issues/493)) ([770ba93](https://github.com/Daily-Nerd/daimon/commit/770ba9324dd2602b540b84c1b3388f0e7648382b))
* **cli:** origin cooldown is a budget, not a session-wide ban ([#501](https://github.com/Daily-Nerd/daimon/issues/501)) ([c29c5da](https://github.com/Daily-Nerd/daimon/commit/c29c5da06bc5a7eec0567dc7157d1fb0df554557))
* **cli:** the age gate no longer waves stale questions through ([#499](https://github.com/Daily-Nerd/daimon/issues/499)) ([93306cf](https://github.com/Daily-Nerd/daimon/commit/93306cf4d1e6de3d39c0b3fe1ab2158212349fba))
* **policy:** mint item ids at 12 hex, not 6 ([#494](https://github.com/Daily-Nerd/daimon/issues/494)) ([9a4be4b](https://github.com/Daily-Nerd/daimon/commit/9a4be4b447b1ea57e903b27c550b5b3c4a4b5242))
* **recall:** age-gate stale injections — &gt;7d items need a 3-term match to fire ([#455](https://github.com/Daily-Nerd/daimon/issues/455)) ([71cd2af](https://github.com/Daily-Nerd/daimon/commit/71cd2afed5b488d27294c37681a29c53deaa3084))
* **recall:** count matched terms on word boundaries, not substrings ([#498](https://github.com/Daily-Nerd/daimon/issues/498)) ([c42ad43](https://github.com/Daily-Nerd/daimon/commit/c42ad437f322336b3a75ffcc843f20e8b63edfdc))
* **scoring:** soft-clip the trust ceiling so it bounds order instead of erasing it ([#497](https://github.com/Daily-Nerd/daimon/issues/497)) ([5e8f1d0](https://github.com/Daily-Nerd/daimon/commit/5e8f1d03252e1a818aee227db3549bdd879151fe))
* **serializer:** verify the chunk-cache producer — served-model envelope, replay attribution ([#466](https://github.com/Daily-Nerd/daimon/issues/466)) ([4598f27](https://github.com/Daily-Nerd/daimon/commit/4598f27d8d2481ecb159152e63ac5e54d542db89))
* **stats:** say when no rescue path exists, instead of reporting it as unused ([#479](https://github.com/Daily-Nerd/daimon/issues/479)) ([e66caf6](https://github.com/Daily-Nerd/daimon/commit/e66caf67e56f532b3293f2e7db5e4ac08c390169))
* **stats:** stop mixing host populations in the retention ratio ([#478](https://github.com/Daily-Nerd/daimon/issues/478)) ([431b151](https://github.com/Daily-Nerd/daimon/commit/431b151546876f5111ac4b990ed5030be53c2336))
* **status:** show why a serialize failed, and stop the backend log erasing itself ([#476](https://github.com/Daily-Nerd/daimon/issues/476)) ([f057ed1](https://github.com/Daily-Nerd/daimon/commit/f057ed12df347caeb8ff2073e6bf522c22a8389c))
* **test:** reset llm fallback flag per test — file-pair runs leaked _fallback_used ([#462](https://github.com/Daily-Nerd/daimon/issues/462)) ([3788109](https://github.com/Daily-Nerd/daimon/commit/3788109a52a3373cd68e4f2b9f3c8c17b87c83e8))


### Documentation

* **brand:** wire the phyllotaxis brand mark through README and docs site ([#469](https://github.com/Daily-Nerd/daimon/issues/469)) ([7080adb](https://github.com/Daily-Nerd/daimon/commit/7080adb4f249f31a4d4ae8839335b586fd82f3f4))

## [0.22.1](https://github.com/Daily-Nerd/daimon/compare/v0.22.0...v0.22.1) (2026-07-30)


### Bug Fixes

* **recall:** content-key the injection dedup — cross-origin duplicates were 15.5% of injections ([#454](https://github.com/Daily-Nerd/daimon/issues/454)) ([981e1f1](https://github.com/Daily-Nerd/daimon/commit/981e1f1c5b5e2227d51820e9a0c51bc9b184a692))
* **recall:** skip machine prompts in the recall-inject hook — 37.9% of injections fired at prompts no human wrote ([#453](https://github.com/Daily-Nerd/daimon/issues/453)) ([2300c25](https://github.com/Daily-Nerd/daimon/commit/2300c250121416d4177f7185044b91d9a5dfde5a))


### Documentation

* **blog:** origin-bound corroboration ship story, en + es ([#448](https://github.com/Daily-Nerd/daimon/issues/448)) ([7d00c56](https://github.com/Daily-Nerd/daimon/commit/7d00c5682197664cdd6d07ad3dd18f1ccc20f795))
* **site:** blog post on negative knowledge for coding agents (en + es) ([#396](https://github.com/Daily-Nerd/daimon/issues/396)) ([952cd6d](https://github.com/Daily-Nerd/daimon/commit/952cd6dd5003db0be25b8440a88737d084efe72c))

## [0.22.0](https://github.com/Daily-Nerd/daimon/compare/v0.21.0...v0.22.0) (2026-07-30)


### Features

* **briefing:** render the corroboration badge — separate axis, never a trust class ([#268](https://github.com/Daily-Nerd/daimon/issues/268) slice 4) ([#445](https://github.com/Daily-Nerd/daimon/issues/445)) ([05e30bb](https://github.com/Daily-Nerd/daimon/commit/05e30bb499d369876f4b72642530d0df9e6960a2))
* **capture:** corroboration events — namespaced ledger rows, derived counts ([#268](https://github.com/Daily-Nerd/daimon/issues/268) slice 3) ([#444](https://github.com/Daily-Nerd/daimon/issues/444)) ([51657f2](https://github.com/Daily-Nerd/daimon/commit/51657f2d86a25d3c86b790993a099970a987e124))
* **carry:** corroboration predicate — origin-proven independence, pure ([#268](https://github.com/Daily-Nerd/daimon/issues/268) slice 2) ([#443](https://github.com/Daily-Nerd/daimon/issues/443)) ([2cd6994](https://github.com/Daily-Nerd/daimon/commit/2cd699430cec817853ed194bd48ea7638674169c))
* **policy:** bind item origin at write time ([#268](https://github.com/Daily-Nerd/daimon/issues/268) slice 1) ([#442](https://github.com/Daily-Nerd/daimon/issues/442)) ([ba7202a](https://github.com/Daily-Nerd/daimon/commit/ba7202aac3edb51aa19e0ef817c9b75ae652f7cc))
* **policy:** extract admission pipeline into pure policy module and gate writes on the kill switch ([#428](https://github.com/Daily-Nerd/daimon/issues/428)) ([a17b644](https://github.com/Daily-Nerd/daimon/commit/a17b644c10bf6a457d7c6c48a6bfeadc8aa92e5a))
* **scoring:** trust class as an authority ceiling — recall frequency can never promote belief ([#413](https://github.com/Daily-Nerd/daimon/issues/413)) ([4f02e2e](https://github.com/Daily-Nerd/daimon/commit/4f02e2efc250b1929b38e48bd2e71008dc731102))
* **serializer:** ground Spanish outcome claims (bilingual lexicon) ([#411](https://github.com/Daily-Nerd/daimon/issues/411)) ([0870dd6](https://github.com/Daily-Nerd/daimon/commit/0870dd698d79b16850e6c8674f345f2c9c43a9ca))
* **serializer:** prefer quote spans that preserve temporal detail ([#417](https://github.com/Daily-Nerd/daimon/issues/417)) ([91ce3b0](https://github.com/Daily-Nerd/daimon/commit/91ce3b0ed13daf0bc728ab1ce39d33405c0917f5))
* **store:** value-keyed forget tombstone arc — canonicalization, re-capture gate, hit accounting ([#412](https://github.com/Daily-Nerd/daimon/issues/412)) ([9daf310](https://github.com/Daily-Nerd/daimon/commit/9daf310eabab2b6eeefffbe31a64e9fb080ee81a))
* **teamsync:** gate inbound team content — scope, redaction, forget, and trust now apply on read ([#430](https://github.com/Daily-Nerd/daimon/issues/430)) ([947ddac](https://github.com/Daily-Nerd/daimon/commit/947ddacaa62906eabd88b647a4c04633a389ff39))
* **worldcheck:** extend spot-check to file-exists, branch-state, and dependency-version claim classes ([#399](https://github.com/Daily-Nerd/daimon/issues/399)) ([ecb7faf](https://github.com/Daily-Nerd/daimon/commit/ecb7fafefa817f0726f46b221ddd4c7f4400a30a))


### Bug Fixes

* **cli:** supersede-candidate emission skips values in the forget ledger ([#425](https://github.com/Daily-Nerd/daimon/issues/425)) ([f60f2d9](https://github.com/Daily-Nerd/daimon/commit/f60f2d9e2dcaa5fc75065d649d7f150d011b6818))
* **forget:** append tombstone before rewrite and remove by value so sibling ids cannot survive ([#424](https://github.com/Daily-Nerd/daimon/issues/424)) ([d3556e1](https://github.com/Daily-Nerd/daimon/commit/d3556e12db08e37da7d880a377e0cf9e462ec66c))
* **forget:** purge the serializer chunk cache so deletion covers the pre-redaction window ([#429](https://github.com/Daily-Nerd/daimon/issues/429)) ([7f73080](https://github.com/Daily-Nerd/daimon/commit/7f730804e1f1bcf4aa9c865ce511b9ccdee7ec89))
* **recall:** resolve forgotten tombstones by content key so sibling-id copies in historical sessions cannot survive rebuild ([#435](https://github.com/Daily-Nerd/daimon/issues/435)) ([59271b6](https://github.com/Daily-Nerd/daimon/commit/59271b6070ce0bf850a78c17498b3f1e0717065a))
* **serializer:** quote verification no longer accepts daimon's own injected text as witness ([#441](https://github.com/Daily-Nerd/daimon/issues/441)) ([4710e17](https://github.com/Daily-Nerd/daimon/commit/4710e1725dae7030d0ad0ca5b88ac303ea618344))


### Documentation

* **pitch:** align PITCH.md with shipped reality ([#393](https://github.com/Daily-Nerd/daimon/issues/393)) ([522a217](https://github.com/Daily-Nerd/daimon/commit/522a217bba088fa4f65324b0b79ad90b50e6df5b))

## [0.21.0](https://github.com/Daily-Nerd/daimon/compare/v0.20.0...v0.21.0) (2026-07-29)


### Features

* **cli:** configure --init — guided wizard for env and team setup ([#386](https://github.com/Daily-Nerd/daimon/issues/386)) ([11d26d4](https://github.com/Daily-Nerd/daimon/commit/11d26d45df9aeda59f065011698ff87ed2e3450b))
* **hooks:** heartbeat liveness for hung-serialize detection ([#382](https://github.com/Daily-Nerd/daimon/issues/382)) ([292bd73](https://github.com/Daily-Nerd/daimon/commit/292bd734d078cb752dac4bc65edc4ef0c1de4692))
* **scars:** qualification filter for the harvest — obligations or no candidate ([#385](https://github.com/Daily-Nerd/daimon/issues/385)) ([42e1a8a](https://github.com/Daily-Nerd/daimon/commit/42e1a8a311dc1723680acf63f07dab767b1a6e5c))
* **serializer:** deterministic auto-pin for hard-imperative constraints ([#381](https://github.com/Daily-Nerd/daimon/issues/381)) ([5c22f72](https://github.com/Daily-Nerd/daimon/commit/5c22f7215e0d16a14f226809e574c786ab036efc))
* **team:** scope-routed dual-write across multiple remotes ([#388](https://github.com/Daily-Nerd/daimon/issues/388)) ([b388191](https://github.com/Daily-Nerd/daimon/commit/b388191104d071c031cfc2e1ebcf7a9e325c77d8))


### Bug Fixes

* **llm:** preflight no longer kills the no-key rescue on explicit litellm ([#389](https://github.com/Daily-Nerd/daimon/issues/389)) ([b92308f](https://github.com/Daily-Nerd/daimon/commit/b92308f6c339921f015688b53d0d809764bdb00d))


### Documentation

* **scars:** give scar harvest the receipts-grade discovery path ([#384](https://github.com/Daily-Nerd/daimon/issues/384)) ([7261fd8](https://github.com/Daily-Nerd/daimon/commit/7261fd8640c7c1477245effb85edaddb239b0c60))
* **scars:** promote the i18n .md-link landmine to active (0024) ([#373](https://github.com/Daily-Nerd/daimon/issues/373)) ([35062e8](https://github.com/Daily-Nerd/daimon/commit/35062e8f07552fd5417ada5f6c9c638b78aa98cb))
* **site:** concept blog post on verbatim vs inferred trust classes (en + es) ([#371](https://github.com/Daily-Nerd/daimon/issues/371)) ([d4da62b](https://github.com/Daily-Nerd/daimon/commit/d4da62bc581fb859a2ff4cdd8f31619b744d7560))

## [0.20.0](https://github.com/Daily-Nerd/daimon/compare/v0.19.0...v0.20.0) (2026-07-22)


### Features

* **briefing:** deterministic external-state spot-check for carried claims ([#366](https://github.com/Daily-Nerd/daimon/issues/366)) ([75b05b8](https://github.com/Daily-Nerd/daimon/commit/75b05b8cd2e9f8717ea1dc5e13d926bd1885897f))
* **heal:** perspective-diverse extraction as the escalation tier for failed serializes ([#363](https://github.com/Daily-Nerd/daimon/issues/363)) ([d9c3251](https://github.com/Daily-Nerd/daimon/commit/d9c325116dcf6109fb3b39475a16ace6aadf5303))
* **serializer:** bind verbatim items to transcript message ids at capture time ([#361](https://github.com/Daily-Nerd/daimon/issues/361)) ([ef90d61](https://github.com/Daily-Nerd/daimon/commit/ef90d615fa0e16e3049e0907f300f8ffe87e8e91))
* **serializer:** ground success claims in tool results and exit codes at capture time ([#362](https://github.com/Daily-Nerd/daimon/issues/362)) ([268134b](https://github.com/Daily-Nerd/daimon/commit/268134bd956d77241b6ea0ececb4371e9bec4c04))
* **skill:** teach the MCP tool surface as a first-class alternative to CLI commands ([#356](https://github.com/Daily-Nerd/daimon/issues/356)) ([9ffc400](https://github.com/Daily-Nerd/daimon/commit/9ffc400ce2a8260896c59e2962e3382527c60ce7))


### Documentation

* **site:** blog release post for 0.19.0 (en + es) ([#353](https://github.com/Daily-Nerd/daimon/issues/353)) ([a32819b](https://github.com/Daily-Nerd/daimon/commit/a32819b5d7e2496fe19c6691b1495e79907d5ce8))

## [0.19.0](https://github.com/Daily-Nerd/daimon/compare/v0.18.0...v0.19.0) (2026-07-21)


### Features

* **cli:** daimon forget — item removal with a tombstone event ([#322](https://github.com/Daily-Nerd/daimon/issues/322)) ([3fa223c](https://github.com/Daily-Nerd/daimon/commit/3fa223c9a1bb81e0d78220acb9ff2ff3c8418f21))
* **docs:** Docusaurus documentation site with GitHub Pages deploy ([#325](https://github.com/Daily-Nerd/daimon/issues/325)) ([df6b8d2](https://github.com/Daily-Nerd/daimon/commit/df6b8d25fb0c50efbfe7d08ef2f272ebf595c9e1))
* **mcp:** opt-in read-only MCP server over stdio ([#347](https://github.com/Daily-Nerd/daimon/issues/347)) ([1159f46](https://github.com/Daily-Nerd/daimon/commit/1159f46727b92268c1f2b3df5481da5ad9c9c6da))
* **serializer:** content-addressed chunk-extraction cache ([#48](https://github.com/Daily-Nerd/daimon/issues/48) slice 1) ([#348](https://github.com/Daily-Nerd/daimon/issues/348)) ([0e5db26](https://github.com/Daily-Nerd/daimon/commit/0e5db263d1328f6a145cb5c7efa2e3db1cfaad06))
* **site:** blog — canonical home for announcements, with bilingual inaugural post ([#338](https://github.com/Daily-Nerd/daimon/issues/338)) ([88740fa](https://github.com/Daily-Nerd/daimon/commit/88740fa944c6790efe37e538338717a9a85f165b))


### Bug Fixes

* **llm:** give the command fallback its own deadline budget ([#346](https://github.com/Daily-Nerd/daimon/issues/346)) ([fe89f79](https://github.com/Daily-Nerd/daimon/commit/fe89f797eca0de9e94a963186aced0539751e3aa))
* **site:** Spanish landing page — wire translate() into custom index ([#340](https://github.com/Daily-Nerd/daimon/issues/340)) ([40268bb](https://github.com/Daily-Nerd/daimon/commit/40268bbf8d1ab192d65f073faaf2ff02a71d3b71))
* **stats:** scope the stale-hook warning to auto-brief-capable hosts ([#350](https://github.com/Daily-Nerd/daimon/issues/350)) ([947cfd9](https://github.com/Daily-Nerd/daimon/commit/947cfd9da8d67167c41ab3a5245eae124d38e8ed))


### Documentation

* **readme:** slim README to pitch, install, and docs-site links ([#327](https://github.com/Daily-Nerd/daimon/issues/327)) ([3d87d4d](https://github.com/Daily-Nerd/daimon/commit/3d87d4d7820e8a0a74eb156d52e73507b7e1e0e3))
* **site:** complete Spanish coverage — all remaining doc pages translated ([#336](https://github.com/Daily-Nerd/daimon/issues/336)) ([f0ba938](https://github.com/Daily-Nerd/daimon/commit/f0ba938d8b9d97f653db0c39554c255ddca6312f))
* **site:** concepts pages — trust classes, carry, receipts, item lifecycle ([#329](https://github.com/Daily-Nerd/daimon/issues/329)) ([7fc22c8](https://github.com/Daily-Nerd/daimon/commit/7fc22c88a46814fa79f1b62415d12b2a9ce77bda))
* **site:** curation — return internal-history pages to the repo ([#332](https://github.com/Daily-Nerd/daimon/issues/332)) ([5c22419](https://github.com/Daily-Nerd/daimon/commit/5c2241914da7dda72d4ff779584bdacc22fd16c0))
* **site:** prose pass on host pages — user tone, no repo-internal references ([#333](https://github.com/Daily-Nerd/daimon/issues/333)) ([f545271](https://github.com/Daily-Nerd/daimon/commit/f545271345f0b36c9286adddab419652cb6b3dec))
* **site:** quickstart — install to first briefing in one page ([#328](https://github.com/Daily-Nerd/daimon/issues/328)) ([4787e3a](https://github.com/Daily-Nerd/daimon/commit/4787e3a5be93a7a1b7ec7d7d037284ce91f2fa6d))
* **site:** Spanish first pass — quickstart and concepts pages ([#334](https://github.com/Daily-Nerd/daimon/issues/334)) ([0285665](https://github.com/Daily-Nerd/daimon/commit/0285665bbbfb0b1c444fbd0161cfdf656caed432))

## [0.18.0](https://github.com/Daily-Nerd/daimon/compare/v0.17.0...v0.18.0) (2026-07-17)


### Features

* **serializer:** opt-in per-item scene traces, indexed for recall ([#318](https://github.com/Daily-Nerd/daimon/issues/318)) ([e85b181](https://github.com/Daily-Nerd/daimon/commit/e85b181fd991c402af13833c77d7fd3746c32f27))


### Bug Fixes

* **bench:** key and pin the scene-traces flag so runs never share cache lanes ([#320](https://github.com/Daily-Nerd/daimon/issues/320)) ([7e2fbd4](https://github.com/Daily-Nerd/daimon/commit/7e2fbd405934822d272999b685055b52d862aa21))
* **llm:** extract fenced JSON from anywhere in a model response ([#313](https://github.com/Daily-Nerd/daimon/issues/313)) ([38cfb93](https://github.com/Daily-Nerd/daimon/commit/38cfb937150992c8426a1711f346e6e25276bac7))
* **serializer:** add a per-run nonce to retry markers so gateway caches cannot pin a bad response through heal ([#315](https://github.com/Daily-Nerd/daimon/issues/315)) ([d756bfb](https://github.com/Daily-Nerd/daimon/commit/d756bfb994cbc62b4c418be99be8bb5dfec1f95f))
* **serializer:** scale the deadline to the wave plan and persist chunk partials across heals ([#316](https://github.com/Daily-Nerd/daimon/issues/316)) ([6e18433](https://github.com/Daily-Nerd/daimon/commit/6e184332359f19ba0e48866d1827e667e1aab314))
* **stats:** collapse adjacent-duplicate result lines in the capture fold ([#308](https://github.com/Daily-Nerd/daimon/issues/308)) ([a16c0f4](https://github.com/Daily-Nerd/daimon/commit/a16c0f4c3ff4ac107d4c5a8ac7b28865b2a2e47f))

## [0.17.0](https://github.com/Daily-Nerd/daimon/compare/v0.16.1...v0.17.0) (2026-07-16)


### Features

* **cli:** add resolve --dry-run — look before the write ([#306](https://github.com/Daily-Nerd/daimon/issues/306)) ([4318911](https://github.com/Daily-Nerd/daimon/commit/43189112caa4cef395a5fd1fb9d8c0df015ce878)), closes [#304](https://github.com/Daily-Nerd/daimon/issues/304)
* **serializer:** capture external-artifact identifiers verbatim (D-014) ([#290](https://github.com/Daily-Nerd/daimon/issues/290)) ([e4e7a1e](https://github.com/Daily-Nerd/daimon/commit/e4e7a1eb407612a08b5cb1e7a69c4a2a35c6cf32)), closes [#287](https://github.com/Daily-Nerd/daimon/issues/287)


### Bug Fixes

* **hooks:** skip sweep_orphans candidates the ledger already shows failed ([#301](https://github.com/Daily-Nerd/daimon/issues/301)) ([1574519](https://github.com/Daily-Nerd/daimon/commit/157451925a3f64c5c8576c9d3a34f8b3ec770649))
* **llm:** enforce the total deadline mid-response, not just between calls ([#302](https://github.com/Daily-Nerd/daimon/issues/302)) ([c2e3d36](https://github.com/Daily-Nerd/daimon/commit/c2e3d36c2bd85e2f462dbad7b4710770dd06e515)), closes [#298](https://github.com/Daily-Nerd/daimon/issues/298)
* **recall:** dedupe results by item content — one hit per distinct item, newest checkpoint wins ([#289](https://github.com/Daily-Nerd/daimon/issues/289)) ([b9afc5b](https://github.com/Daily-Nerd/daimon/commit/b9afc5b40a0a399597d2518215f3e4eb9c2f8db4)), closes [#288](https://github.com/Daily-Nerd/daimon/issues/288)
* **serializer:** strip code-owned provenance keys at the parse boundary ([#295](https://github.com/Daily-Nerd/daimon/issues/295)) ([2ca8237](https://github.com/Daily-Nerd/daimon/commit/2ca8237bf201729a54a45b2dcd32ad457ea58505)), closes [#292](https://github.com/Daily-Nerd/daimon/issues/292)
* **stats:** instrument resolve — usage counters for resolve, resolve:ambiguous, resolve:no-match ([#305](https://github.com/Daily-Nerd/daimon/issues/305)) ([e21633c](https://github.com/Daily-Nerd/daimon/commit/e21633c4794fd296667bac5bc0d45460a3d92b59)), closes [#303](https://github.com/Daily-Nerd/daimon/issues/303)
* **status:** give the format-drift warning a direction sense ([#297](https://github.com/Daily-Nerd/daimon/issues/297)) ([e4bc89d](https://github.com/Daily-Nerd/daimon/commit/e4bc89db7c121bea35f6285a1fc9f8dcd3871e53)), closes [#294](https://github.com/Daily-Nerd/daimon/issues/294)
* **store:** make transcript_unchanged version-aware ([#296](https://github.com/Daily-Nerd/daimon/issues/296)) ([d649371](https://github.com/Daily-Nerd/daimon/commit/d649371f960f0ff05b58ab354b9e9177c5a75a9a)), closes [#293](https://github.com/Daily-Nerd/daimon/issues/293)

## [0.16.1](https://github.com/Daily-Nerd/daimon/compare/v0.16.0...v0.16.1) (2026-07-14)


### Bug Fixes

* **config:** raise default DAIMON_TIMEOUT 120 -&gt; 420 to fit real serialize calls ([#285](https://github.com/Daily-Nerd/daimon/issues/285)) ([14a689c](https://github.com/Daily-Nerd/daimon/commit/14a689cac24f4ab65086a2d2d6ea19467dbef9db)), closes [#284](https://github.com/Daily-Nerd/daimon/issues/284)
* **team:** default-closed per-remote scope gate on checkpoint dual-write ([#281](https://github.com/Daily-Nerd/daimon/issues/281)) ([c255c76](https://github.com/Daily-Nerd/daimon/commit/c255c76d09685c10e817bec1642fc1d2bb49e762)), closes [#279](https://github.com/Daily-Nerd/daimon/issues/279)


### Documentation

* **demo:** fix the flag-rerun recipe — delete the checkpoint before re-serializing ([#286](https://github.com/Daily-Nerd/daimon/issues/286)) ([c31cdf5](https://github.com/Daily-Nerd/daimon/commit/c31cdf5a1580c2f8fdbe2ffe2d3d1f068afc48eb)), closes [#283](https://github.com/Daily-Nerd/daimon/issues/283)

## [0.16.0](https://github.com/Daily-Nerd/daimon/compare/v0.15.0...v0.16.0) (2026-07-13)


### Features

* **hooks:** daimon hooks status — detect stale installed hook copies ([#271](https://github.com/Daily-Nerd/daimon/issues/271)) ([917b731](https://github.com/Daily-Nerd/daimon/commit/917b731d0ec8e526d57d22aa3dee0762c0cb86b9))
* **recall:** warm the index at write time — rebuild off the first-prompt path ([#248](https://github.com/Daily-Nerd/daimon/issues/248)) ([1f05f46](https://github.com/Daily-Nerd/daimon/commit/1f05f46bdd557a297728aef86c0a08446bedc318))
* **recall:** zero-match scoped search reports where matches exist ([#260](https://github.com/Daily-Nerd/daimon/issues/260)) ([8a169cb](https://github.com/Daily-Nerd/daimon/commit/8a169cb78ca4c9b5bf62799d7458375fb44c0d1b))
* **skill:** teach agents to use memory — recall on reference, resolve to close loops ([#258](https://github.com/Daily-Nerd/daimon/issues/258)) ([8b6da55](https://github.com/Daily-Nerd/daimon/commit/8b6da55801d94b05f6a3fb09ffef7fa9e96d00d7))
* **status:** silent-capture alarm — sessions observed vs checkpoints written ([#270](https://github.com/Daily-Nerd/daimon/issues/270)) ([889d1ee](https://github.com/Daily-Nerd/daimon/commit/889d1ee0e77947fc5b699cd6448c5bf51c15d1d0))


### Bug Fixes

* **hooks:** package Codex lifecycle hooks in `daimon hooks install` ([#263](https://github.com/Daily-Nerd/daimon/issues/263)) ([2b57c2a](https://github.com/Daily-Nerd/daimon/commit/2b57c2a8fba2df63906040eac5a429b2cdf3e521)), closes [#262](https://github.com/Daily-Nerd/daimon/issues/262)
* **llm:** backend failure log carries stdout too — CLIs that error on stdout no longer leave a bare header ([#251](https://github.com/Daily-Nerd/daimon/issues/251)) ([9af0559](https://github.com/Daily-Nerd/daimon/commit/9af055973e2e5aa610114a923a5b3d2136c792b8))
* **recall:** index liveness fold reuses store.is_resolved — one rule, no drift ([#256](https://github.com/Daily-Nerd/daimon/issues/256)) ([e63c068](https://github.com/Daily-Nerd/daimon/commit/e63c068fdc619b323953c52d9af1c5ee61ef266f))
* **recall:** resolve events invalidate the index — events.jsonl joins the fingerprint ([#247](https://github.com/Daily-Nerd/daimon/issues/247)) ([ed66be2](https://github.com/Daily-Nerd/daimon/commit/ed66be27db8728a6fa2f00ee354a75cc4cd5d29a))


### Documentation

* document serializer chunking knobs in configuration.md ([#253](https://github.com/Daily-Nerd/daimon/issues/253)) ([da93321](https://github.com/Daily-Nerd/daimon/commit/da93321d4b321040a989e2e8f5abd8463459d226))

## [0.15.0](https://github.com/Daily-Nerd/daimon/compare/v0.14.0...v0.15.0) (2026-07-11)


### Features

* **cli:** cross-project context switching — daimon projects + --slug on brief/recall ([#244](https://github.com/Daily-Nerd/daimon/issues/244)) ([fbdf461](https://github.com/Daily-Nerd/daimon/commit/fbdf461eddec2495ef0beac4cc2320be8a440704))
* **recall:** item-level supersession from typed links — recency stops crying wolf ([#242](https://github.com/Daily-Nerd/daimon/issues/242)) ([0437f85](https://github.com/Daily-Nerd/daimon/commit/0437f858247415a50eb8ca1d353e2e53139a42c4)), closes [#234](https://github.com/Daily-Nerd/daimon/issues/234)
* **status:** surface unattributed recall items — dark matter made visible ([#239](https://github.com/Daily-Nerd/daimon/issues/239)) ([c2047a0](https://github.com/Daily-Nerd/daimon/commit/c2047a0ed1a39277a9851c8eaa7a3684c2c884a9))


### Bug Fixes

* **recall:** stamped checkpoints outrank stampless in the supersession frontier ([#241](https://github.com/Daily-Nerd/daimon/issues/241)) ([7b030ad](https://github.com/Daily-Nerd/daimon/commit/7b030ad4147d711b600b305261b6b56e686eb68a))
* **stats:** count status as ops polling, not a deliberate re-read ([#236](https://github.com/Daily-Nerd/daimon/issues/236)) ([e47d0b3](https://github.com/Daily-Nerd/daimon/commit/e47d0b3ed95044f26555b706308cb78897539a83))
* **stats:** reclassify too-short error lines as skips at fold time ([#238](https://github.com/Daily-Nerd/daimon/issues/238)) ([5e1be74](https://github.com/Daily-Nerd/daimon/commit/5e1be746acda6c04e393d6ebb539b78d59675070))

## [0.14.0](https://github.com/Daily-Nerd/daimon/compare/v0.13.0...v0.14.0) (2026-07-11)


### Features

* **briefing:** staleness budget for carried items — last_verified stamp + age-aware brief warning ([#220](https://github.com/Daily-Nerd/daimon/issues/220)) ([08c463a](https://github.com/Daily-Nerd/daimon/commit/08c463ab40ed4987c763ce42e54613535a4798b5))
* **heal:** live progress indicator during re-serialize ([#227](https://github.com/Daily-Nerd/daimon/issues/227)) ([6bc1a93](https://github.com/Daily-Nerd/daimon/commit/6bc1a93377dfb10b858ebe7799a3de548e67c0f3))
* **hosts:** debounced finalizer flushes windsurf session tails after quiet period ([#212](https://github.com/Daily-Nerd/daimon/issues/212)) ([8be2f40](https://github.com/Daily-Nerd/daimon/commit/8be2f403559e8be2935c4de82aa13d51a405470a))
* **serializer:** stamp checkpoints with the resolved backend and model ([#231](https://github.com/Daily-Nerd/daimon/issues/231)) ([276aa70](https://github.com/Daily-Nerd/daimon/commit/276aa706198936e166abbda19ca02195ace30905))
* **skill:** session-start brief pull covers team briefings — closes the windsurf injection gap ([#216](https://github.com/Daily-Nerd/daimon/issues/216)) ([46947b2](https://github.com/Daily-Nerd/daimon/commit/46947b27dbffe36ad85be01d46f429b2dca24f52))
* **store:** stamp checkpoints with the git branch at capture time ([#228](https://github.com/Daily-Nerd/daimon/issues/228)) ([323cb10](https://github.com/Daily-Nerd/daimon/commit/323cb104e63945ee5b813bf8fc469f848087d509))


### Bug Fixes

* **carry:** stop inheriting quote_verified:false — failed-check stamps are fresh-only signals ([#213](https://github.com/Daily-Nerd/daimon/issues/213)) ([2f0c5ee](https://github.com/Daily-Nerd/daimon/commit/2f0c5eee883a40954642ed41af7b105e6ffcb84a))
* **cli:** brief --team renders teammates from the header-only fallback path ([#224](https://github.com/Daily-Nerd/daimon/issues/224)) ([97ddf46](https://github.com/Daily-Nerd/daimon/commit/97ddf46a05fc9cba3143013803b114a655d1a6e7))
* **llm:** log stderr on command-backend empty output and retry it like an empty response ([#226](https://github.com/Daily-Nerd/daimon/issues/226)) ([935f6fe](https://github.com/Daily-Nerd/daimon/commit/935f6fe2782dda92d596dacb0b1e928df492fc09))
* **serializer:** copy-paste quote discipline + unicode punctuation folding in tier-f verify ([#210](https://github.com/Daily-Nerd/daimon/issues/210)) ([9dc646e](https://github.com/Daily-Nerd/daimon/commit/9dc646eff0eb4e6b5ae3b3f14121507c85c7e66a))
* **teamsync:** surface uncommitted pending checkpoints in team status ([#218](https://github.com/Daily-Nerd/daimon/issues/218)) ([fab7ae3](https://github.com/Daily-Nerd/daimon/commit/fab7ae323fc00d4987eb4afc33984b56f56335a1))


### Documentation

* field-tested backend/model matrix — measured, dated, versioned ([#229](https://github.com/Daily-Nerd/daimon/issues/229)) ([0f4b80e](https://github.com/Daily-Nerd/daimon/commit/0f4b80e9061850ed9b7de737e4ea1ca9440d4171))

## [0.13.0](https://github.com/Daily-Nerd/daimon/compare/v0.12.3...v0.13.0) (2026-07-10)


### Features

* **configure:** live progress indicator while --test runs the backend roundtrip ([#183](https://github.com/Daily-Nerd/daimon/issues/183)) ([b857851](https://github.com/Daily-Nerd/daimon/commit/b857851a0b0160678ea2fd551c35dc715a3f1c1a)), closes [#182](https://github.com/Daily-Nerd/daimon/issues/182)
* **heal:** add --force to override the one-retry-ever cap ([#191](https://github.com/Daily-Nerd/daimon/issues/191)) ([2e7c1d6](https://github.com/Daily-Nerd/daimon/commit/2e7c1d6efc50b0a3ae83dd7397b1e33c34f4dd20))
* **hosts:** port the orphan catch-up sweep to Codex session-start ([#189](https://github.com/Daily-Nerd/daimon/issues/189)) ([394e22d](https://github.com/Daily-Nerd/daimon/commit/394e22d0f988cca0a2f2a10b8eb15a64c7011d2e))
* **llm:** command-backend input spec — arg/file prompt delivery ([#190](https://github.com/Daily-Nerd/daimon/issues/190)) ([1382b78](https://github.com/Daily-Nerd/daimon/commit/1382b78aaa3bdffce097ba11678637b43f623f98)), closes [#58](https://github.com/Daily-Nerd/daimon/issues/58)
* **receipts:** prefer vitni keygen for public-key derivation, openssl fallback ([#207](https://github.com/Daily-Nerd/daimon/issues/207)) ([d246c25](https://github.com/Daily-Nerd/daimon/commit/d246c25880392428bc5f024ccc17d3077b764b77))
* **receipts:** signed provenance receipts for checkpoints via vitni (opt-in) ([#205](https://github.com/Daily-Nerd/daimon/issues/205)) ([afa2b92](https://github.com/Daily-Nerd/daimon/commit/afa2b92a49d114f52ff7b3ca35f380505239e810))
* **team:** architect-authored project layout for the team sidecar ([#201](https://github.com/Daily-Nerd/daimon/issues/201)) ([b34811b](https://github.com/Daily-Nerd/daimon/commit/b34811bb4a7b516236f00f8d81e80116e2872195))


### Bug Fixes

* **carry:** add quantity-conflict guard to stop unlinked twin false merge ([#187](https://github.com/Daily-Nerd/daimon/issues/187)) ([8c5939a](https://github.com/Daily-Nerd/daimon/commit/8c5939adc39f91f5aa4ba2d71df01a25363c3f69)), closes [#173](https://github.com/Daily-Nerd/daimon/issues/173)
* **cli:** stop status misreporting quote-verification warnings as a serialize crash ([#195](https://github.com/Daily-Nerd/daimon/issues/195)) ([c8d22ac](https://github.com/Daily-Nerd/daimon/commit/c8d22ac6753d182117fd1bcd558b3771b08ecd0a))
* **hooks:** close the claude --resume capture gap ([#186](https://github.com/Daily-Nerd/daimon/issues/186)) ([c354c7e](https://github.com/Daily-Nerd/daimon/commit/c354c7e193beeb2ae5ff55f117eaf6b189ece7e2)), closes [#185](https://github.com/Daily-Nerd/daimon/issues/185)


### Documentation

* add environment-variable reference ([#198](https://github.com/Daily-Nerd/daimon/issues/198)) ([a3da832](https://github.com/Daily-Nerd/daimon/commit/a3da83258218ec0fe8008816749f0fac6627411c))
* add team memory setup guide ([#199](https://github.com/Daily-Nerd/daimon/issues/199)) ([71d6a70](https://github.com/Daily-Nerd/daimon/commit/71d6a70044904dec6e2fcb8753044ee7cc50295f))

## [0.12.3](https://github.com/Daily-Nerd/daimon/compare/v0.12.2...v0.12.3) (2026-07-09)


### Bug Fixes

* **plugin:** remove duplicate hooks declaration from the plugin manifest ([#180](https://github.com/Daily-Nerd/daimon/issues/180)) ([34903f7](https://github.com/Daily-Nerd/daimon/commit/34903f741b5a01d0b83199e32126df1d33c00dbd)), closes [#179](https://github.com/Daily-Nerd/daimon/issues/179)

## [0.12.2](https://github.com/Daily-Nerd/daimon/compare/v0.12.1...v0.12.2) (2026-07-09)


### Bug Fixes

* **packaging:** complete PyPI metadata — project URLs, classifiers, keywords, license in the wheel ([#177](https://github.com/Daily-Nerd/daimon/issues/177)) ([b05aeae](https://github.com/Daily-Nerd/daimon/commit/b05aeae5d1db7def1aad9cfcc7abdf2220d37e6a)), closes [#176](https://github.com/Daily-Nerd/daimon/issues/176)

## [0.12.1](https://github.com/Daily-Nerd/daimon/compare/v0.12.0...v0.12.1) (2026-07-09)


### Bug Fixes

* **anchor:** derive the drift-scan item walk from the shared schema ([#163](https://github.com/Daily-Nerd/daimon/issues/163)) ([75b0466](https://github.com/Daily-Nerd/daimon/commit/75b04664ae09f17970f3309b29e77405308fc8e1))
* **briefing:** stop fuzzy-withholding live items against id-bearing closed loops ([#156](https://github.com/Daily-Nerd/daimon/issues/156)) ([4977578](https://github.com/Daily-Nerd/daimon/commit/4977578b3bb06f4b17e4ebda3c442d572baf771a))
* **briefing:** validate active_topic quotes in the LLM-render gate ([#164](https://github.com/Daily-Nerd/daimon/issues/164)) ([7e08d30](https://github.com/Daily-Nerd/daimon/commit/7e08d30e6a32ff601e203a1b94694a0cd4aaeae8))
* **carry:** exclude verified reversals from twin candidacy so the freeze cannot erase them ([#169](https://github.com/Daily-Nerd/daimon/issues/169)) ([887b0ed](https://github.com/Daily-Nerd/daimon/commit/887b0ed5f5eacaaf53ec4be11579a1ecafda3134)), closes [#167](https://github.com/Daily-Nerd/daimon/issues/167)
* **carry:** full-vocabulary fallback for link targets that generic subtraction strips ([#170](https://github.com/Daily-Nerd/daimon/issues/170)) ([fce854a](https://github.com/Daily-Nerd/daimon/commit/fce854aa5b3e1ce13a6c602baa189bdf07d6b2ac)), closes [#168](https://github.com/Daily-Nerd/daimon/issues/168)
* **hooks:** ledger in-process capture failures so status and heal see them ([#157](https://github.com/Daily-Nerd/daimon/issues/157)) ([25598d5](https://github.com/Daily-Nerd/daimon/commit/25598d58fc84443f7ff41e2bd93445d41071044d))
* **redact:** close plaintext log seams outside the redaction choke point ([#153](https://github.com/Daily-Nerd/daimon/issues/153)) ([06ac859](https://github.com/Daily-Nerd/daimon/commit/06ac8598441671f30f0e1de2d5bd9f4c611a2dab))
* **store:** make same-second resolution ties content-deterministic ([#154](https://github.com/Daily-Nerd/daimon/issues/154)) ([77d0f3a](https://github.com/Daily-Nerd/daimon/commit/77d0f3a45348b4b30f80857c2cccb65186cd4113))
* **store:** stop cross-project first_seen bleed and tolerate corrupt checkpoint pointers ([#140](https://github.com/Daily-Nerd/daimon/issues/140)) ([77988aa](https://github.com/Daily-Nerd/daimon/commit/77988aa525bd501ee98e99253d51e84dc5653f5d))
* **teamsync:** guard git timeouts into offline degradation + non-interactive credential handling ([#137](https://github.com/Daily-Nerd/daimon/issues/137)) ([d9c3c03](https://github.com/Daily-Nerd/daimon/commit/d9c3c03377729f2d2e378933b21a79e754afc63c))
* **teamsync:** scope sync commit to the author's own directory ([#152](https://github.com/Daily-Nerd/daimon/issues/152)) ([38dbc8a](https://github.com/Daily-Nerd/daimon/commit/38dbc8ab72ccaafa185e185f21e9b2b5168c59fb))


### Documentation

* **readme:** add a recorded demo of the trust loop ([#172](https://github.com/Daily-Nerd/daimon/issues/172)) ([b84fbde](https://github.com/Daily-Nerd/daimon/commit/b84fbde56f59f3354213b620e5686a58b6fa00e5)), closes [#171](https://github.com/Daily-Nerd/daimon/issues/171)

## [0.12.0](https://github.com/Daily-Nerd/daimon/compare/v0.11.1...v0.12.0) (2026-07-08)


### Features

* **serializer:** verify verbatim quotes against transcript at serialize time ([#126](https://github.com/Daily-Nerd/daimon/issues/126)) ([6766046](https://github.com/Daily-Nerd/daimon/commit/6766046d6595e2d3c342baf122bdd2fe1d44350e))


### Bug Fixes

* **briefing:** reject and tolerate null text/quote instead of crashing the render ([#135](https://github.com/Daily-Nerd/daimon/issues/135)) ([fe6637d](https://github.com/Daily-Nerd/daimon/commit/fe6637d309dc75648075a3ac0f4bd1cb30aa1a85))
* **redact:** close secret-leak gaps for quoted keys, token prefixes, and password-only URLs ([#133](https://github.com/Daily-Nerd/daimon/issues/133)) ([f66b64e](https://github.com/Daily-Nerd/daimon/commit/f66b64e53f407171052f79f8ff9dca6e79cd994e))


### Documentation

* add Codecov coverage badge to root and plugin READMEs ([#131](https://github.com/Daily-Nerd/daimon/issues/131)) ([aead9fe](https://github.com/Daily-Nerd/daimon/commit/aead9fe8a2200d39ef5bb8b0ebc72ff1f146751f))

## [0.11.1](https://github.com/Daily-Nerd/daimon/compare/v0.11.0...v0.11.1) (2026-07-08)


### Documentation

* propagate 0.6.0–0.11.0 reality into public docs ([#121](https://github.com/Daily-Nerd/daimon/issues/121)) ([0ceb2b5](https://github.com/Daily-Nerd/daimon/commit/0ceb2b54897ff6303c5ab1c38c70b7bf5531e255))
* split per-host setup guides into docs/hosts/ ([#124](https://github.com/Daily-Nerd/daimon/issues/124)) ([cf6cc55](https://github.com/Daily-Nerd/daimon/commit/cf6cc55c85bb35d112600fb74d2a04133d1be1ba))

## [0.11.0](https://github.com/Daily-Nerd/daimon/compare/v0.10.0...v0.11.0) (2026-07-08)


### Features

* **redact:** extend redaction to remaining transcript-persistence seams ([#116](https://github.com/Daily-Nerd/daimon/issues/116)) ([738ebe6](https://github.com/Daily-Nerd/daimon/commit/738ebe6d4e9e69741ffabd59e0e81d363a26cf9d)), closes [#109](https://github.com/Daily-Nerd/daimon/issues/109)


### Documentation

* **plugin:** rewrite package README for PyPI ([#118](https://github.com/Daily-Nerd/daimon/issues/118)) ([#119](https://github.com/Daily-Nerd/daimon/issues/119)) ([6df3745](https://github.com/Daily-Nerd/daimon/commit/6df374565f87d5f4b99ceda6103b2e046edc0226))

## [0.10.0](https://github.com/Daily-Nerd/daimon/compare/v0.9.0...v0.10.0) (2026-07-07)


### Features

* **brief:** reject path for supersede candidates — hint in annotation, evidence-free reject ([#112](https://github.com/Daily-Nerd/daimon/issues/112)) ([542fdcd](https://github.com/Daily-Nerd/daimon/commit/542fdcd015c8656f77876df3beee14775ae653a0))
* **brief:** withhold event-resolved items — evidence-gated reverify ([#103](https://github.com/Daily-Nerd/daimon/issues/103)) ([#107](https://github.com/Daily-Nerd/daimon/issues/107)) ([0ae8f12](https://github.com/Daily-Nerd/daimon/commit/0ae8f1268859cc64a9459e9d391b77583a057bd8))
* **scar:** add deadend for exact-shape guards on host transcript rows failing silently ([3affcb2](https://github.com/Daily-Nerd/daimon/commit/3affcb24543efd81809a34223541f93bcb059100))
* **schema:** typed supersedes links with candidate events — detect, offer, human confirms ([#110](https://github.com/Daily-Nerd/daimon/issues/110)) ([b45619a](https://github.com/Daily-Nerd/daimon/commit/b45619a5c9c1167a3f95e0a0f84c5249d5cbfcec))
* **stats:** distinguish hook-driven briefings from deliberate re-reads ([#101](https://github.com/Daily-Nerd/daimon/issues/101)) ([aecec3b](https://github.com/Daily-Nerd/daimon/commit/aecec3bcfd726522eb43b36e366368b06dd8dff1))
* **store:** append-only resolution events — supersede-not-delete lifecycle ([#102](https://github.com/Daily-Nerd/daimon/issues/102)) ([#105](https://github.com/Daily-Nerd/daimon/issues/105)) ([304f9c7](https://github.com/Daily-Nerd/daimon/commit/304f9c7fd34d87f1a6f8f7b0a8fab5551d0dfaf4))
* **store:** capture-time secret redaction on checkpoint and event writes ([#108](https://github.com/Daily-Nerd/daimon/issues/108)) ([83cdba0](https://github.com/Daily-Nerd/daimon/commit/83cdba0a10fa94085ac2696b964f125042645895))

## [0.9.0](https://github.com/Daily-Nerd/daimon/compare/v0.8.2...v0.9.0) (2026-07-07)


### Features

* **cli:** header-only brief fallback by default, full body opt-in ([#97](https://github.com/Daily-Nerd/daimon/issues/97)) ([da89330](https://github.com/Daily-Nerd/daimon/commit/da8933041ac0527c116a04b9db58d428984a9862))

## [0.8.2](https://github.com/Daily-Nerd/daimon/compare/v0.8.1...v0.8.2) (2026-07-07)


### Bug Fixes

* **cli:** stamp uncaught crashes with a timestamp header before the traceback ([#93](https://github.com/Daily-Nerd/daimon/issues/93)) ([e282c1f](https://github.com/Daily-Nerd/daimon/commit/e282c1fec2347a85bff88e30a6b850e6a2411d93))
* **release:** reach through release-please's tagged TOML values in the uv.lock jsonpath ([#86](https://github.com/Daily-Nerd/daimon/issues/86)) ([968ae42](https://github.com/Daily-Nerd/daimon/commit/968ae42b802c4bf18c646ed49cb6d189ec53c148))
* **skill:** frontmatter name matches the skill directory name ([#91](https://github.com/Daily-Nerd/daimon/issues/91)) ([8b09e50](https://github.com/Daily-Nerd/daimon/commit/8b09e50917ea43c62af54e384ade7c2caa27bee5))
* **skill:** install the Windsurf global skill into the skills directory, not memories ([#89](https://github.com/Daily-Nerd/daimon/issues/89)) ([606be08](https://github.com/Daily-Nerd/daimon/commit/606be0868b6499ab3df9afee0abadb8bc1c6021c))
* **store:** carry reads only the project's own latest pointer ([#95](https://github.com/Daily-Nerd/daimon/issues/95)) ([468ba04](https://github.com/Daily-Nerd/daimon/commit/468ba0464bb7fd222fd7611569bd67584616c699))

## [0.8.1](https://github.com/Daily-Nerd/daimon/compare/v0.8.0...v0.8.1) (2026-07-06)


### Documentation

* **hosts:** Windsurf terminal briefing is permanent — no hook channel reaches the agent ([#82](https://github.com/Daily-Nerd/daimon/issues/82)) ([8fe88c6](https://github.com/Daily-Nerd/daimon/commit/8fe88c6ff1ddd9f0ec864ecd683af5d0441e64f5))

## [0.8.0](https://github.com/Daily-Nerd/daimon/compare/v0.7.0...v0.8.0) (2026-07-04)


### Features

* **cli:** rich-parity for remaining human-facing output ([#76](https://github.com/Daily-Nerd/daimon/issues/76)) ([9e0920f](https://github.com/Daily-Nerd/daimon/commit/9e0920f37086b76b0329ddd2206da320de89a1db))
* **hosts:** serialize Windsurf sessions from the native Cascade transcript ([#71](https://github.com/Daily-Nerd/daimon/issues/71)) ([5d8d4e8](https://github.com/Daily-Nerd/daimon/commit/5d8d4e8589541c5b8ae85dd0273a681f98d8c6a1))

## [0.7.0](https://github.com/Daily-Nerd/daimon/compare/v0.6.0...v0.7.0) (2026-07-04)


### Features

* **cli:** daimon skill — portable agent skill installed per host ([#67](https://github.com/Daily-Nerd/daimon/issues/67)) ([2ccbb9a](https://github.com/Daily-Nerd/daimon/commit/2ccbb9a51bc5cc7b1b4c30077dfb6273dda92ddd))
* **cli:** daimon stats — local usage + capture aggregates, zero phone-home ([#55](https://github.com/Daily-Nerd/daimon/issues/55)) ([b19da46](https://github.com/Daily-Nerd/daimon/commit/b19da46ca11880668756f3f887c7788cae2ad9f1))
* **cli:** rich-parity for stats, recall, hooks, team, and --help ([#69](https://github.com/Daily-Nerd/daimon/issues/69)) ([282ee5e](https://github.com/Daily-Nerd/daimon/commit/282ee5ee85bbfaca5488a70817cafc3ecdb081c4))
* **configure:** `--test` smoke-tests the backend; command stderr lands in a local log ([#57](https://github.com/Daily-Nerd/daimon/issues/57)) ([6e94136](https://github.com/Daily-Nerd/daimon/commit/6e9413680bfb48226c8d2f02e03bfc714dc935a3))


### Bug Fixes

* **configure:** `--test` proves JSON-extraction fitness, not just transport ([#60](https://github.com/Daily-Nerd/daimon/issues/60)) ([11b4e20](https://github.com/Daily-Nerd/daimon/commit/11b4e2049e08ebd423ff6a42335cf1f87dca5490))
* **heal:** survive hung targets; attribute pre-flight errors to their session ([#50](https://github.com/Daily-Nerd/daimon/issues/50)) ([29c7d93](https://github.com/Daily-Nerd/daimon/commit/29c7d93bf2df4928c50fb1d68c0e6064fa583fea))
* **hosts:** Windsurf adapter probe-dumps payloads it previously dropped silently ([#63](https://github.com/Daily-Nerd/daimon/issues/63)) ([e9d0120](https://github.com/Daily-Nerd/daimon/commit/e9d0120524318f66d21b63365a9cf70757025438))
* **serialize:** backend-aware pre-flight — command/claude-cli backends need no API key ([#53](https://github.com/Daily-Nerd/daimon/issues/53)) ([1827604](https://github.com/Daily-Nerd/daimon/commit/1827604872f84ef1475905fd8361f69b3d0b4006))

## [0.6.0](https://github.com/Daily-Nerd/daimon/compare/v0.5.0...v0.6.0) (2026-07-04)


### Features

* **cli:** ship host hook scripts in the package — `daimon hooks install <host>` ([#44](https://github.com/Daily-Nerd/daimon/issues/44)) ([0db3ba0](https://github.com/Daily-Nerd/daimon/commit/0db3ba0c5d83ac1f9c78fe602131e86b4b8d6eee))


### Documentation

* **readme:** PyPI-first quickstart, sample briefing, Windsurf setup, plain-language status ([#47](https://github.com/Daily-Nerd/daimon/issues/47)) ([989b4c0](https://github.com/Daily-Nerd/daimon/commit/989b4c0b60f51697dec5d2c58992a29088aab7b8))

## [0.5.0](https://github.com/Daily-Nerd/daimon/compare/v0.4.0...v0.5.0) (2026-07-03)


### Features

* **hosts:** probe --scan-vscdb — locate Cascade conversations in Windsurf's sqlite state ([#38](https://github.com/Daily-Nerd/daimon/issues/38)) ([0c83a55](https://github.com/Daily-Nerd/daimon/commit/0c83a5574fb41b6d9c08086eb0c7ff9ee5a66181))
* **hosts:** Windsurf Cascade adapter — accumulated transcript, throttled serialize ([#41](https://github.com/Daily-Nerd/daimon/issues/41)) ([98cfa8f](https://github.com/Daily-Nerd/daimon/commit/98cfa8fbf195aed7a3798b64bd56f30b893afc2f))

## [0.4.0](https://github.com/Daily-Nerd/daimon/compare/v0.3.3...v0.4.0) (2026-07-03)


### Features

* **carry:** freeze verbatim items on re-discovery to stop rewording erosion ([#23](https://github.com/Daily-Nerd/daimon/issues/23)) ([72c5846](https://github.com/Daily-Nerd/daimon/commit/72c5846417d54d4dadd0513fcda54a7c436b7183)), closes [#22](https://github.com/Daily-Nerd/daimon/issues/22)
* **hosts:** Windsurf Cascade payload probe — ground truth before the adapter ([#37](https://github.com/Daily-Nerd/daimon/issues/37)) ([00bb1ec](https://github.com/Daily-Nerd/daimon/commit/00bb1ec34fbb610478144ceae0173e3a1441ee39))
* **observability:** silent failures leave traces — crash log surfaced, hung serializes healable, fallback stamped ([#34](https://github.com/Daily-Nerd/daimon/issues/34)) ([7fc3d6f](https://github.com/Daily-Nerd/daimon/commit/7fc3d6fb574fb8ec62d1f1a5ec256e5b997556ce))
* **recall:** AND-then-OR fallback — multi-term queries degrade to ranked partials instead of zeroing out ([#26](https://github.com/Daily-Nerd/daimon/issues/26)) ([69e9879](https://github.com/Daily-Nerd/daimon/commit/69e987926170f11e32cab9140efcfe91614b1206))


### Bug Fixes

* **briefing:** verbatim integrity on every render surface — LLM render post-validated, truncation exemption, untagged trust ([#36](https://github.com/Daily-Nerd/daimon/issues/36)) ([2e1dd8e](https://github.com/Daily-Nerd/daimon/commit/2e1dd8e7102cf7630bca6c4d64af05bff5236e0d))
* **cli:** UX-contract batch — surface messages match behavior (7 repairs) ([#33](https://github.com/Daily-Nerd/daimon/issues/33)) ([d28dd52](https://github.com/Daily-Nerd/daimon/commit/d28dd529228a54a5587b88648fd847a71ee1701d))
* **recall:** fold suggest() haystack — accented Spanish prior work was silenced by the overlap gate ([#32](https://github.com/Daily-Nerd/daimon/issues/32)) ([13226ad](https://github.com/Daily-Nerd/daimon/commit/13226ad3fe1921d6e94d4be961c71c0e5baff925))

## [0.3.3](https://github.com/Daily-Nerd/daimon/compare/v0.3.2...v0.3.3) (2026-07-03)


### Documentation

* propagate D-009 pivot to install-facing artifacts ([#20](https://github.com/Daily-Nerd/daimon/issues/20)) ([e7d5448](https://github.com/Daily-Nerd/daimon/commit/e7d5448f2310cb27751ee72231410383e39f0991)), closes [#19](https://github.com/Daily-Nerd/daimon/issues/19)

## [0.3.2](https://github.com/Daily-Nerd/daimon/compare/v0.3.1...v0.3.2) (2026-07-03)


### Bug Fixes

* **carry:** filter document-frequent terms from dedup identity ([#16](https://github.com/Daily-Nerd/daimon/issues/16)) ([5e593e2](https://github.com/Daily-Nerd/daimon/commit/5e593e264e1349ee6e0b40ff53270049b934f82f))

## [0.3.1](https://github.com/Daily-Nerd/daimon/compare/v0.3.0...v0.3.1) (2026-07-03)


### Bug Fixes

* **version:** derive __version__ from installed metadata ([15c73c6](https://github.com/Daily-Nerd/daimon/commit/15c73c641036a969ffe2b2eb7f9cb862cabcfa60))
* **version:** derive __version__ from installed metadata ([#11](https://github.com/Daily-Nerd/daimon/issues/11)) ([3147490](https://github.com/Daily-Nerd/daimon/commit/3147490aceb82fd786b2e321c043369db8b634b2))

## [0.3.0](https://github.com/Daily-Nerd/daimon/compare/v0.2.0...v0.3.0) (2026-07-03)


### Features

* **harvest:** Spanish scar markers — detector no longer silent on Spanish replies ([#7](https://github.com/Daily-Nerd/daimon/issues/7)) ([7622e75](https://github.com/Daily-Nerd/daimon/commit/7622e7576ebdbc1b97cbe56d8c6a07b8a45681d6))
* **recall:** unicode tokenization + diacritic folding + Spanish stopwords ([#6](https://github.com/Daily-Nerd/daimon/issues/6)) ([db785ce](https://github.com/Daily-Nerd/daimon/commit/db785ce6f9ccd4ed917547f806159b647f4a1427))
* **serializer:** D-012 — preserve transcript language in item text ([a02af81](https://github.com/Daily-Nerd/daimon/commit/a02af819585580f0d2308a9444784ded3a0b4434))
* **serializer:** D-012 — preserve transcript language in item text ([#9](https://github.com/Daily-Nerd/daimon/issues/9)) ([58668dd](https://github.com/Daily-Nerd/daimon/commit/58668ddce75ea40249d8e62e4e319e6241978ca5))

## [0.2.0] — 2026-07-02

The maturity release: real plugin packaging, an unbounded-disk fix, format
versioning, and the complete shared team memory arc.

### Added

- **Shared team memory** — teammates on one repo share a project mind:
  - Phase 1 (#111): opt-in (`DAIMON_TEAM=1`) per-author team mirror under
    `~/.daimon/team/`, `daimon brief --team` with an attributed Teammates
    section. **Schema note:** every checkpoint now carries an `author` field
    (stamped at write time regardless of the flag); team-mirrored copies also
    carry `project_slug`.
  - Phase 2 (#112): `daimon recall <query>` — derived SQLite+FTS5 full-text
    search over local + team checkpoint history; superseded items flagged, not
    hidden; index is disposable and self-rebuilding.
  - Phase 3 (#113): `daimon team <init|sync|status>` — sidecar private-repo
    sync (append-only per-author files, conflict-free by construction),
    ls-remote freshness gate, force-push/rewrite detection,
    author-vs-committer mismatch warning, read-time retention window
    (`DAIMON_TEAM_RETENTION_DAYS`), opportunistic detached sync at SessionStart.
- Claude Code **plugin packaging** (#91): `.claude-plugin/plugin.json` +
  self-listing marketplace — install via `/plugin marketplace add
  Daily-Nerd/daimon` + `/plugin install daimon@daimon`
- **Gemini CLI host adapter** (#106): briefing hook live now; serialize staged
  behind upstream gemini-cli#14715 (`transcript_path` stub)
- Checkpoint **GC** (#92): `DAIMON_CHECKPOINT_KEEP` (default 100) prunes old
  per-session files, never touching pointer-referenced ones; fail-safe aborts
  when the protection set is unknowable
- Checkpoint **format versioning** (#93): `format_version` + `created` stamped
  at write; age computed from `created` (mtime fallback); version-mismatch
  warning in `status`/`brief`
- Scar harvester wired into the serialize path (#100, still opt-in via
  `DAIMON_SCAR_HARVEST`)
- `contradictions_flagged` rendered as its own briefing section; prompt bumped
  to D-010 (#101)
- `daimon anchor --attach <text-match>` (#102): attach a code anchor to a
  cognitive item without hand-editing JSON — makes drift detection reachable
- Shared `hook/_daimon_hook_lib.py` consumed by all six host hooks (#108)
- `daimon --version` flag (#94)
- CI pipeline: full pytest suite on PRs and pushes to `main`, Python 3.10 + 3.13 (#90)

- **Briefing token budget with section-preserving truncation** (#79) — the
  injected plain briefing now fits `DAIMON_BRIEF_MAX_TOKENS` (default 3000,
  `0` = unbounded, estimate = chars/4, no tokenizer dependency). Over budget:
  long items truncate first with `**Label:**` sections preserved over filler,
  then whole items drop lowest-value first (beliefs → uncertainties → oldest
  decisions → lightest open loops, per #78 weights). External verify-first
  items, the active topic, and contradictions are the skeleton — never
  dropped. Every cut is announced with a trim note; under budget the output
  is byte-identical to before.

- **Proactive recall** (#125) — memory that pulls itself. A new
  `UserPromptSubmit` hook matches each prompt against checkpoint history
  (FTS5) and injects up to two "prior work" lines — attributed, trust-marked,
  superseded-flagged — when past sessions genuinely overlap the current ask.
  Silence is the default: no injection without ≥2 salient prompt terms, ≥2
  term overlap in the match, a known project, and a session-scoped cooldown
  (each checkpoint suggested at most once per session; state under
  `~/.daimon/recall_seen/`, disposable). Ranking = FTS5 relevance × #78
  effective weight. Backend is the new `daimon recall-inject` (rc 0 always,
  prompt on stdin); recall index schema bumps to v2 (adds `importance` +
  `first_seen`; auto-rebuilds once). ~150 ms warm. Hosts running an older CLI
  binary get silence, never errors — reinstall the tool to activate.

- **Decay + recency weighting** (#78) — `scoring.effective_weight` orders
  checkpoint items by `importance × recency tier × per-type decay`, with
  non-linear overdue escalation for open questions past their expected
  lifespan: stale items sink, unresolved open loops surface against other
  stale items. Briefing sections (open loops, beliefs, uncertainties) now
  render heaviest-first; decisions stay chronological (serializer contract).
  Pre-D-011 checkpoints get equal neutral weights and render exactly as
  before. Pure stdlib, deterministic.

- **Per-item `importance` + `first_seen`** (#126) — the ranking seed for decay
  (#78) and proactive recall (#125). The serializer now asks the LLM to score
  every checkpoint item 1-10 by consequence (prompt bump D-010 → D-011;
  pre-bump checkpoints fire the usual format warning). Malformed scores are
  clamped or dropped, never a serialize failure. `first_seen` is stamped in
  code at write time: an item whose exact text already appears in the project's
  previous latest checkpoint inherits its birth stamp; new or reworded items
  are stamped with the current checkpoint's `created`. Backward compatible in
  both directions.

### Fixed

- **Heal no longer masquerades as your latest session** (#123): `daimon serialize`
  now stamps the checkpoint's `created` from the transcript's session end (last
  message timestamp, file-mtime fallback) instead of the write clock, so a healed
  old session reports its true age in `status`, `brief`, and team reads. On top of
  that, `store.write_checkpoint` blocks pointer regressions: a checkpoint whose
  session is older than the current `latest.json` (global or per-project) writes
  its per-session file but leaves the pointer — and its prev-N history — untouched.
  Together these make rescuing old failed sessions safe: heal can no longer steal
  the briefing pointer from newer work.

- Serializer resamples once with an attempt nonce when the model's output
  fails schema validation — gateway response caches can no longer pin a bad
  response and make sessions permanently unhealable (#118)
  
- `daimon recall` honors the team retention window — parity with
  `brief --team` (#120)
  
- Fresh install with no `~/.claude/settings.json` no longer crashes the hook
  installer (#109)
  
- Fetch+merge in team sync works on machines with no git identity, e.g. CI
  runners (#113)

### Changed

- `emotional_valence` removed from the serializer schema (#101). Existing
  checkpoints will show a one-time format-version notice — expected.


## [0.1.0] — 2026-07-01

Initial development version. Everything below shipped issue-by-issue on `main`
before a changelog existed; issue numbers are the source of truth.

### Added

- Core pipeline: serialize a session transcript into a cognitive checkpoint at
  session end, render a "while you were away" briefing at session start
- Hooks for Claude Code (SessionStart/SessionEnd) and Codex, with installer
  scripts; hermes entry-point integration
- Pluggable LLM backend: LiteLLM, arbitrary command, and claude-cli headless,
  with `auto` detection (#16)
- Hierarchical chunk merge for long transcripts (#28)
- Self-healing capture: opportunistic serialize retry at SessionStart (#26),
  with heal transparency and `--dry-run` (#86)
- `daimon configure`: backend detection wizard writing `~/.daimon/env` (#48)
- Rich CLI rendering with plain-text fallback (#56)
- Cognition↔code drift detection v1: anchor cognitive items to code entities,
  flag stale anchors (#60)
- Per-session serialize accountability: `serialize.log` as a first-class
  ledger, hung/failed classification (#27, #72, #73)
- `daimon status` health verdict + sibling-bucket split detection (#84)
- Transcript scar harvester: zero-LLM regex pass seeding scar candidates (#76)
- Briefing decision cap: recent-N decisions with overflow marker (#77)
- `write-checkpoint` introspection path with `--source` provenance (#23)
- `serialize --project` routing flag (#34)

### Fixed

- Checkpoint project identity keyed on raw cwd forked phantom buckets for
  subdirectory sessions (#74)
- `daimon brief` ignored cwd and showed the global checkpoint (#57)
- Too-short transcripts are a benign skip, not a serialize failure — no more
  false status alarms or pointless heal retries (#88)
- Serialize tests leaked result lines into the real `~/.daimon` logs (#54)
