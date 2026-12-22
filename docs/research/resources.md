# Что уже существует

Срез 22 декабря 2026 года, UTC. Задача реестра — найти доступные результаты и понять пределы повторного использования. Упоминание не означает, что пакет установлен, протестирован или выбран зависимостью. Приоритет сейчас у таблиц и протоколов авторов. В [машиночитаемом каталоге](assets.csv) приведены адреса, метки лицензий из API и ревизии для наборов Hugging Face. Пустая или неоднозначная метка требует изучения условий соответствующего источника.

## Что брать в первую очередь

| Потребность | Готовое решение | Ограничение |
| --- | --- | --- |
| Изменять схему общения, сохраняя наблюдаемость | [Hugging Face SwarmLab](https://github.com/huggingface/swarmlab). Спецификация эксперимента, роли, память, бюджет, журнал, повторная оценка, ветвление, экспорт Parquet | Повтор подсчёта по журналу дешёвый. После смены действий будущие ответы в журнале неизвестны. Ветвление требует новых вычислений |
| Сравнивать правила выбора модели | [RouterBench](https://github.com/withmartian/routerbench), [LLMRouterBench](https://github.com/ynulihao/LLMRouterBench), [RouteLLM](https://github.com/lm-sys/RouteLLM) | Готовые матрицы ответов и реализация маршрутизатора предпочтений. Предпочтение ответов и прохождение тестов патча дают разные метки |
| Перенести сравнение на шаги внутри задачи | [TwinRouterBench](https://arxiv.org/abs/2605.18859) | Не путать оценку одного действия в фиксированном состоянии с итогом после изменения последующих действий |
| Сопоставить результаты агентных сред | [SWE-bench/experiments](https://github.com/SWE-bench/experiments/tree/main/evaluation/verified), [OpenHands/benchmarks](https://github.com/OpenHands/benchmarks), [SWE-bench](https://github.com/SWE-bench/SWE-bench) | Для обзора использовать сведения о версии среды, количестве попыток и оценщике. Полнота полей зависит от конкретной подачи |
| Разбирать причины отказов | [MAST и MAST-Data](https://arxiv.org/abs/2503.13657), [AgentRx](https://github.com/microsoft/AgentRx), [AgentLens](https://github.com/agentlens-framework/agentlens) | Разметка первой ошибки, категории отказа и качества успешного решения закрывает разные вопросы |
| Сравнивать автоматическую настройку | [DSPy](https://github.com/stanfordnlp/dspy), [ADAS](https://github.com/ShengranHu/ADAS), [AFlow](https://github.com/FoundationAgents/AFlow), [GEPA](https://github.com/gepa-ai/gepa) | Разделить подбор инструкций, изменение программы и отбор по нескольким критериям. Учитывать стоимость поиска и число доступов к оценочной выборке |
| Проверять опыт между сессиями | [A-MEM](https://github.com/WujiangXu/A-mem-sys), [Mem0](https://github.com/mem0ai/mem0), [MemoryArena](https://memoryarena.github.io/), [VibeMemBench](https://arxiv.org/abs/2609.23570) | Сравнить заявленные условия чтения, записи и передачи. Сохранение записи, правильное извлечение и полезный эффект измерять отдельно |

**Вывод.** Значительная часть инфраструктуры уже существует. Самое ценное для SwarmLift сейчас — согласовать единицы результата, версии, расходы и качество проверок в разных исследованиях. Стандартизировать все среды до того, как найден устойчивый эффект, преждевременно.

## Альтернативы для отдельных компонентов

| Область | Источники | Решение на этой стадии |
| --- | --- | --- |
| Исполнитель кода | [mini-SWE-agent](https://github.com/SWE-agent/mini-swe-agent), [SWE-agent](https://github.com/SWE-agent/SWE-agent), [OpenHands](https://github.com/OpenHands/OpenHands) | Различать интерфейсы агента. Даже с одной моделью это разные экспериментальные условия |
| Координация | [LangGraph](https://github.com/langchain-ai/langgraph), [Microsoft Agent Framework](https://github.com/microsoft/agent-framework), [ChatDev](https://github.com/OpenBMB/ChatDev) | Заимствовать описание состояний, передачи управления и ролей. [AutoGen](https://github.com/microsoft/autogen) учитывать как историческую реализацию, репозиторий помечен архивным |
| Выполнение и оценка | [Inspect AI](https://github.com/UKGovernmentBEIS/inspect_ai), [Inspect Evals](https://github.com/UKGovernmentBEIS/inspect_evals), [Harbor](https://github.com/harbor-framework/harbor) | Сравнивать идентификаторы заданий, версии окружений и протоколы оценки. Собственный универсальный стенд пока избыточен |
| Трассировка | [OpenTelemetry](https://github.com/open-telemetry/semantic-conventions), [Phoenix](https://github.com/Arize-ai/phoenix), [Langfuse](https://github.com/langfuse/langfuse) | Использовать понятия вызова, шага и длительности. Не подразумевать согласие на отправку содержимого задач |
| Доступ к моделям | [LiteLLM](https://github.com/BerriAI/litellm) | Сопоставлять API-расходы там, где известен тариф. Квоты подписок и разрешённые способы доступа определяет провайдер |
| Перенос в другие сферы | [τ-bench](https://github.com/sierra-research/tau-bench), [τ²-bench](https://github.com/sierra-research/tau2-bench), [OSWorld](https://arxiv.org/abs/2404.07972) | Полезны для многократного успеха и конечного состояния. Несопоставимы напрямую с долей исправлений в репозиториях |

## Открытые данные по вопросам

В таблице различаются задания, попытки, оценки и модели. У одного задания бывает несколько попыток. Иногда одна и та же попытка распространяется в нескольких производных датасетах. Объёмы нельзя суммировать без анализа происхождения.

| Набор | Что опубликовано | Где полезен и что может исказить результат |
| --- | --- | --- |
| [SWE-bench Verified](https://huggingface.co/datasets/SWE-bench/SWE-bench_Verified) | 500 задач, тесты, эталонные изменения | Общие идентификаторы для H1–H4. Сам набор не содержит все прогоны, а проверка отдельных решений ненадёжна |
| [Сырые траектории Verified](https://huggingface.co/datasets/tarsur385/swebench-verified-trajectories) и [производные признаки](https://huggingface.co/datasets/tarsur385/swev-trm-trajectories-25models) | Журналы и преобразованные представления | Для H3 важно, доступен ли признак до решения. Не считать две упаковки независимыми подтверждениями |
| [Nebius SWE-agent-trajectories](https://huggingface.co/datasets/nebius/SWE-agent-trajectories) | 80 036 попыток, модель, ID, исход, журнал и патч | Повторы для H1/H3. Частоты моделей, состав задач и условия отбора неодинаковы |
| [SWE-rebench OpenHands](https://huggingface.co/datasets/nebius/SWE-rebench-openhands-trajectories) | Многошаговые траектории Qwen3-Coder с OpenHands | Внутри одной задачи можно отделять сложность от удачи запуска. Не даёт прямой оценки переключения провайдера |
| [NVIDIA Open-SWE-Traces](https://huggingface.co/datasets/nvidia/Open-SWE-Traces) | Партиции с журналами агентов | Повторная оценка сходных правил на других средах в опубликованных работах. Уточнять конкретные подмножества и ревизии |
| [SWE-Gym](https://huggingface.co/datasets/SWE-Gym/SWE-Gym) и [OpenHands Sampled Trajectories](https://huggingface.co/datasets/SWE-Gym/OpenHands-Sampled-Trajectories) | Задачи и попытки для обучения агентов и проверяющих | Изучать разделение обучения и оценки. Особенно опасно пересечение по задаче между этими этапами |
| [SWE-smith](https://huggingface.co/datasets/SWE-bench/SWE-smith) и [траектории](https://huggingface.co/datasets/SWE-bench/SWE-smith-trajectories) | Синтетически порождённые ошибки, окружения и примеры решений | Известный источник нарушения полезен для проверки. Распределение искусственных ошибок отличается от реальных обращений |
| [SWE-rebench](https://huggingface.co/datasets/nebius/SWE-rebench) и [выборки лидерборда](https://huggingface.co/datasets/nebius/SWE-rebench-leaderboard) | Задачи с датами для проверки переноса | Для H4 сравнивать релиз модели и дату задачи. Публикация позднее отсечки уменьшает только часть риска утечки |
| [SWE-bench Pro](https://huggingface.co/datasets/ScaleAI/SWE-bench_Pro) | Публичная часть более широкого теста | Уточнять разбиение. Выводы о закрытой части по открытым задачам не следуют |
| [LiveCodeBench](https://huggingface.co/datasets/livecodebench/code_generation_lite), [BigCodeBench](https://huggingface.co/datasets/bigcode/bigcodebench) | Код, оцениваемый тестами | Для H4/H5 полезны как другой класс проверок. Короткая программа и изменение репозитория требуют разных навыков |
| [Open LLM Leaderboard](https://huggingface.co/datasets/open-llm-leaderboard/results), [MMLU-Pro](https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro) | Результаты моделей и отдельный набор вопросов | Для анализа профилей и надёжности рангов. Не предсказывают автоматически агентное поведение |
| [Arena 55k](https://huggingface.co/datasets/lmarena-ai/arena-human-preference-55k), [Arena 140k](https://huggingface.co/datasets/lmarena-ai/arena-human-preference-140k), [RewardBench](https://huggingface.co/datasets/allenai/reward-bench) | Предпочтения людей и проверка моделей вознаграждения | Измеряют другие стороны качества. До объединения проверить повторяющиеся диалоги и различия разметки |
| [PRM800K](https://github.com/openai/prm800k), [AgentRewardBench](https://agent-reward-bench.github.io/) | Пошаговые метки математических решений и экспертная разметка веб-действий | Различать правильность шага, итог, побочный эффект и повторение бесполезного действия |

## Наиболее опасный источник ошибочного вывода

В [аудите OpenAI](https://openai.com/index/why-we-no-longer-evaluate-swe-bench-verified/) изучены 27,6% заданий Verified, преимущественно сложных для моделей. У как минимум 59,4% **этой подвыборки** обнаружены тесты, отбрасывающие функционально верные решения. Доля среди всех задач из такого отбора неизвестна. [Независимая работа о процедуре аудита](https://arxiv.org/abs/2610.05830) показывает, почему сходство с эталоном и срабатывание автоматического детектора также слабы без проверки самого детектора.

Для каждого заявления о выигрыше на Verified нужны точная редакция тестов, способ учёта инфраструктурных отказов и подтверждение на другом наборе. Открытая карточка датасета не гарантирует право распространять код из всех входящих репозиториев. Исходные траектории и пользовательские данные в SwarmLift не включены.
