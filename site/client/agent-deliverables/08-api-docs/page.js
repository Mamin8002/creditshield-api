(function (window, document) {
  'use strict';
  const CONTRACT_RAW = "{\n  \"openapi\": \"3.1.0\",\n  \"info\": {\n    \"title\": \"CreditShield API\",\n    \"description\": \"Основной API CreditShield: анализ анкеты, пояснение переданных банком официальных причин решения и диалог с клиентом по созданному объяснению. Внутренние функции сайта и кабинета сотрудников не входят в этот API-контракт. Факторы ML-оценки не являются официальными причинами решения банка.\",\n    \"version\": \"1.0.0\"\n  },\n  \"paths\": {\n    \"/api/v1/explain\": {\n      \"post\": {\n        \"tags\": [\n          \"explanations\"\n        ],\n        \"summary\": \"Объяснить результат анализа анкеты\",\n        \"description\": \"Принимает нормализованные признаки анкеты, выполняет анализ и возвращает клиентское пояснение. Официальные причины банка в этом методе не передаются. Для вызова метода требуется действующий API-ключ в заголовке X-Bank-API-Key.\",\n        \"operationId\": \"explain_api_v1_explain_post\",\n        \"requestBody\": {\n          \"content\": {\n            \"application/json\": {\n              \"schema\": {\n                \"$ref\": \"#/components/schemas/ExplainRequest\"\n              }\n            }\n          },\n          \"required\": true\n        },\n        \"responses\": {\n          \"200\": {\n            \"description\": \"Пояснение по факторам анкеты без официальных причин банка.\",\n            \"content\": {\n              \"application/json\": {\n                \"schema\": {\n                  \"$ref\": \"#/components/schemas/ExplanationResponse\"\n                },\n                \"example\": {\n                  \"dialog_id\": \"d2a4b8e3-1d66-4a2d-8f10-8f0011223344\",\n                  \"explanation\": \"При анализе анкеты наибольшее внимание привлекли сведения об использовании кредитного лимита.\",\n                  \"official_reasons_provided\": false,\n                  \"disclaimer\": \"\"\n                }\n              }\n            }\n          },\n          \"401\": {\n            \"description\": \"API-ключ отсутствует, недействителен, отозван или истёк.\"\n          },\n          \"403\": {\n            \"description\": \"API-ключ не имеет необходимых прав, организация отключена или IP не разрешён.\"\n          },\n          \"429\": {\n            \"description\": \"Превышен лимит запросов API-ключа. Повторите запрос после интервала Retry-After.\"\n          },\n          \"422\": {\n            \"description\": \"Validation Error\",\n            \"content\": {\n              \"application/json\": {\n                \"schema\": {\n                  \"$ref\": \"#/components/schemas/HTTPValidationError\"\n                }\n              }\n            }\n          }\n        },\n        \"x-creditshield-runtime-status\": \"implemented\",\n        \"security\": [\n          {\n            \"BankApiKey\": []\n          }\n        ]\n      }\n    },\n    \"/api/v1/bank/explain\": {\n      \"post\": {\n        \"tags\": [\n          \"bank-integration\"\n        ],\n        \"summary\": \"Объяснить решение банка по заявке\",\n        \"description\": \"Принимает признаки заявки и необязательные нормализованные коды официальных причин банка. Этот метод — основной вход для банковской интеграции. Для вызова метода требуется действующий API-ключ в заголовке X-Bank-API-Key. Передавайте только нормализованные категории причин из BankReasonCode. Внутренние коды банка сопоставляются на стороне банковской интеграции.\",\n        \"operationId\": \"bank_explain_api_v1_bank_explain_post\",\n        \"requestBody\": {\n          \"content\": {\n            \"application/json\": {\n              \"schema\": {\n                \"$ref\": \"#/components/schemas/BankExplainRequest\"\n              }\n            }\n          },\n          \"required\": true\n        },\n        \"responses\": {\n          \"200\": {\n            \"description\": \"Первичное пояснение с учётом переданных банком официальных причин.\",\n            \"content\": {\n              \"application/json\": {\n                \"schema\": {\n                  \"$ref\": \"#/components/schemas/ExplanationResponse\"\n                },\n                \"example\": {\n                  \"dialog_id\": \"8f9b2d1f-54d8-4668-9011-123456789abc\",\n                  \"explanation\": \"При рассмотрении заявки банк учёл сведения об истории платежей и долговой нагрузке. Можно подробнее разобрать эти обстоятельства.\",\n                  \"official_reasons_provided\": true,\n                  \"disclaimer\": \"\"\n                }\n              }\n            }\n          },\n          \"401\": {\n            \"description\": \"API-ключ отсутствует, недействителен, отозван или истёк.\"\n          },\n          \"403\": {\n            \"description\": \"API-ключ не имеет необходимых прав, организация отключена или IP не разрешён.\"\n          },\n          \"429\": {\n            \"description\": \"Превышен лимит запросов API-ключа. Повторите запрос после интервала Retry-After.\"\n          },\n          \"422\": {\n            \"description\": \"Validation Error\",\n            \"content\": {\n              \"application/json\": {\n                \"schema\": {\n                  \"$ref\": \"#/components/schemas/HTTPValidationError\"\n                }\n              }\n            }\n          }\n        },\n        \"x-creditshield-runtime-status\": \"implemented\",\n        \"security\": [\n          {\n            \"BankApiKey\": []\n          }\n        ]\n      }\n    },\n    \"/api/v1/chat\": {\n      \"post\": {\n        \"tags\": [\n          \"customer-dialogue\"\n        ],\n        \"summary\": \"Продолжить диалог с клиентом банка\",\n        \"description\": \"Принимает dialog_id, ранее выданный методом /api/v1/bank/explain или /api/v1/explain, и текст сообщения клиента. Возвращает ответ в рамках того же диалога. Продолжить диалог можно только с API-ключом организации, создавшей его. Для вызова метода требуется действующий API-ключ в заголовке X-Bank-API-Key.\",\n        \"operationId\": \"chat_api_v1_chat_post\",\n        \"requestBody\": {\n          \"content\": {\n            \"application/json\": {\n              \"schema\": {\n                \"$ref\": \"#/components/schemas/ChatRequest\"\n              }\n            }\n          },\n          \"required\": true\n        },\n        \"responses\": {\n          \"200\": {\n            \"description\": \"Successful Response\",\n            \"content\": {\n              \"application/json\": {\n                \"schema\": {\n                  \"$ref\": \"#/components/schemas/ChatResponse\"\n                }\n              }\n            }\n          },\n          \"401\": {\n            \"description\": \"API-ключ отсутствует, недействителен, отозван или истёк.\"\n          },\n          \"403\": {\n            \"description\": \"API-ключ не имеет необходимых прав, организация отключена или IP не разрешён.\"\n          },\n          \"429\": {\n            \"description\": \"Превышен лимит запросов API-ключа. Повторите запрос после интервала Retry-After.\"\n          },\n          \"422\": {\n            \"description\": \"Validation Error\",\n            \"content\": {\n              \"application/json\": {\n                \"schema\": {\n                  \"$ref\": \"#/components/schemas/HTTPValidationError\"\n                }\n              }\n            }\n          }\n        },\n        \"x-creditshield-runtime-status\": \"implemented\",\n        \"security\": [\n          {\n            \"BankApiKey\": []\n          }\n        ]\n      }\n    }\n  },\n  \"components\": {\n    \"schemas\": {\n      \"BankExplainRequest\": {\n        \"properties\": {\n          \"features\": {\n            \"$ref\": \"#/components/schemas/CustomerFeatures\"\n          },\n          \"official_reason_codes\": {\n            \"items\": {\n              \"$ref\": \"#/components/schemas/BankReasonCode\"\n            },\n            \"type\": \"array\",\n            \"maxItems\": 7,\n            \"title\": \"Official Reason Codes\"\n          }\n        },\n        \"additionalProperties\": false,\n        \"type\": \"object\",\n        \"required\": [\n          \"features\"\n        ],\n        \"title\": \"BankExplainRequest\",\n        \"example\": {\n          \"features\": {\n            \"DebtRatio\": 0.36,\n            \"MonthlyIncome\": 5200,\n            \"NumberOfDependents\": 1,\n            \"NumberOfOpenCreditLinesAndLoans\": 8,\n            \"NumberOfTime30-59DaysPastDueNotWorse\": 1,\n            \"NumberOfTime60-89DaysPastDueNotWorse\": 0,\n            \"NumberOfTimes90DaysLate\": 0,\n            \"NumberRealEstateLoansOrLines\": 1,\n            \"RevolvingUtilizationOfUnsecuredLines\": 0.72,\n            \"age\": 43\n          },\n          \"official_reason_codes\": [\n            \"payment_history\",\n            \"debt_burden\"\n          ]\n        }\n      },\n      \"BankReasonCode\": {\n        \"type\": \"string\",\n        \"enum\": [\n          \"payment_history\",\n          \"credit_utilization\",\n          \"debt_burden\",\n          \"income_verification\",\n          \"active_credit_commitments\",\n          \"credit_history_completeness\",\n          \"application_data\"\n        ],\n        \"title\": \"BankReasonCode\",\n        \"description\": \"Partner-neutral reason categories; bank-specific codes must be mapped upstream.\"\n      },\n      \"ChatRequest\": {\n        \"properties\": {\n          \"dialog_id\": {\n            \"type\": \"string\",\n            \"maxLength\": 64,\n            \"minLength\": 16,\n            \"title\": \"Dialog Id\"\n          },\n          \"message\": {\n            \"type\": \"string\",\n            \"maxLength\": 2000,\n            \"minLength\": 1,\n            \"title\": \"Message\"\n          },\n          \"feature_changes\": {\n            \"additionalProperties\": {\n              \"type\": \"number\"\n            },\n            \"type\": \"object\",\n            \"title\": \"Feature Changes\",\n            \"description\": \"Необязательные точные значения для сценарного пересчёта; ключи — имена 10 признаков.\"\n          }\n        },\n        \"additionalProperties\": false,\n        \"type\": \"object\",\n        \"required\": [\n          \"dialog_id\",\n          \"message\"\n        ],\n        \"title\": \"ChatRequest\",\n        \"example\": {\n          \"dialog_id\": \"8f9b2d1f-54d8-4668-9011-123456789abc\",\n          \"feature_changes\": {},\n          \"message\": \"Что больше всего повлияло на оценку?\"\n        }\n      },\n      \"ChatResponse\": {\n        \"properties\": {\n          \"dialog_id\": {\n            \"type\": \"string\",\n            \"title\": \"Dialog Id\",\n            \"description\": \"Идентификатор исходного диалога.\"\n          },\n          \"answer\": {\n            \"type\": \"string\",\n            \"title\": \"Answer\",\n            \"description\": \"Ответ на сообщение клиента.\"\n          },\n          \"scenario_updated\": {\n            \"type\": \"boolean\",\n            \"title\": \"Scenario Updated\",\n            \"description\": \"Был ли выполнен сценарный пересчёт после feature_changes.\",\n            \"default\": false\n          }\n        },\n        \"additionalProperties\": false,\n        \"type\": \"object\",\n        \"required\": [\n          \"dialog_id\",\n          \"answer\"\n        ],\n        \"title\": \"ChatResponse\",\n        \"example\": {\n          \"answer\": \"Использование доступного кредитного лимита — один из факторов, который учитывается при анализе анкеты. Могу подробнее пояснить, как этот показатель отражается на оценке.\",\n          \"dialog_id\": \"8f9b2d1f-54d8-4668-9011-123456789abc\",\n          \"scenario_updated\": false\n        }\n      },\n      \"CustomerFeatures\": {\n        \"properties\": {\n          \"RevolvingUtilizationOfUnsecuredLines\": {\n            \"anyOf\": [\n              {\n                \"type\": \"number\"\n              },\n              {\n                \"type\": \"null\"\n              }\n            ],\n            \"title\": \"Revolvingutilizationofunsecuredlines\",\n            \"description\": \"Доля использованного необеспеченного возобновляемого лимита.\"\n          },\n          \"age\": {\n            \"anyOf\": [\n              {\n                \"type\": \"number\",\n                \"maximum\": 120.0,\n                \"minimum\": 0.0\n              },\n              {\n                \"type\": \"null\"\n              }\n            ],\n            \"title\": \"Age\",\n            \"description\": \"Возраст в годах.\"\n          },\n          \"NumberOfTime30-59DaysPastDueNotWorse\": {\n            \"anyOf\": [\n              {\n                \"type\": \"number\",\n                \"minimum\": 0.0\n              },\n              {\n                \"type\": \"null\"\n              }\n            ],\n            \"title\": \"Numberoftime30-59Dayspastduenotworse\"\n          },\n          \"DebtRatio\": {\n            \"anyOf\": [\n              {\n                \"type\": \"number\",\n                \"minimum\": 0.0\n              },\n              {\n                \"type\": \"null\"\n              }\n            ],\n            \"title\": \"Debtratio\",\n            \"description\": \"Коэффициент долговой нагрузки из датасета.\"\n          },\n          \"MonthlyIncome\": {\n            \"anyOf\": [\n              {\n                \"type\": \"number\",\n                \"minimum\": 0.0\n              },\n              {\n                \"type\": \"null\"\n              }\n            ],\n            \"title\": \"Monthlyincome\",\n            \"description\": \"Ежемесячный доход; валюта зависит от исходного источника.\"\n          },\n          \"NumberOfOpenCreditLinesAndLoans\": {\n            \"anyOf\": [\n              {\n                \"type\": \"number\",\n                \"minimum\": 0.0\n              },\n              {\n                \"type\": \"null\"\n              }\n            ],\n            \"title\": \"Numberofopencreditlinesandloans\"\n          },\n          \"NumberOfTimes90DaysLate\": {\n            \"anyOf\": [\n              {\n                \"type\": \"number\",\n                \"minimum\": 0.0\n              },\n              {\n                \"type\": \"null\"\n              }\n            ],\n            \"title\": \"Numberoftimes90Dayslate\"\n          },\n          \"NumberRealEstateLoansOrLines\": {\n            \"anyOf\": [\n              {\n                \"type\": \"number\",\n                \"minimum\": 0.0\n              },\n              {\n                \"type\": \"null\"\n              }\n            ],\n            \"title\": \"Numberrealestateloansorlines\"\n          },\n          \"NumberOfTime60-89DaysPastDueNotWorse\": {\n            \"anyOf\": [\n              {\n                \"type\": \"number\",\n                \"minimum\": 0.0\n              },\n              {\n                \"type\": \"null\"\n              }\n            ],\n            \"title\": \"Numberoftime60-89Dayspastduenotworse\"\n          },\n          \"NumberOfDependents\": {\n            \"anyOf\": [\n              {\n                \"type\": \"number\",\n                \"minimum\": 0.0\n              },\n              {\n                \"type\": \"null\"\n              }\n            ],\n            \"title\": \"Numberofdependents\"\n          }\n        },\n        \"additionalProperties\": false,\n        \"type\": \"object\",\n        \"required\": [\n          \"RevolvingUtilizationOfUnsecuredLines\",\n          \"age\",\n          \"NumberOfTime30-59DaysPastDueNotWorse\",\n          \"DebtRatio\",\n          \"MonthlyIncome\",\n          \"NumberOfOpenCreditLinesAndLoans\",\n          \"NumberOfTimes90DaysLate\",\n          \"NumberRealEstateLoansOrLines\",\n          \"NumberOfTime60-89DaysPastDueNotWorse\",\n          \"NumberOfDependents\"\n        ],\n        \"title\": \"CustomerFeatures\"\n      },\n      \"ExplainRequest\": {\n        \"properties\": {\n          \"features\": {\n            \"$ref\": \"#/components/schemas/CustomerFeatures\"\n          }\n        },\n        \"additionalProperties\": false,\n        \"type\": \"object\",\n        \"required\": [\n          \"features\"\n        ],\n        \"title\": \"ExplainRequest\",\n        \"example\": {\n          \"features\": {\n            \"DebtRatio\": 0.36,\n            \"MonthlyIncome\": 5200,\n            \"NumberOfDependents\": 1,\n            \"NumberOfOpenCreditLinesAndLoans\": 8,\n            \"NumberOfTime30-59DaysPastDueNotWorse\": 1,\n            \"NumberOfTime60-89DaysPastDueNotWorse\": 0,\n            \"NumberOfTimes90DaysLate\": 0,\n            \"NumberRealEstateLoansOrLines\": 1,\n            \"RevolvingUtilizationOfUnsecuredLines\": 0.72,\n            \"age\": 43\n          }\n        }\n      },\n      \"ExplanationResponse\": {\n        \"properties\": {\n          \"dialog_id\": {\n            \"type\": \"string\",\n            \"title\": \"Dialog Id\",\n            \"description\": \"Идентификатор диалога. Передавайте его в последующих запросах /api/v1/chat.\"\n          },\n          \"explanation\": {\n            \"type\": \"string\",\n            \"title\": \"Explanation\",\n            \"description\": \"Клиентское пояснение, сформированное на основе переданных сведений.\"\n          },\n          \"official_reasons_provided\": {\n            \"type\": \"boolean\",\n            \"title\": \"Official Reasons Provided\",\n            \"description\": \"Передал ли банк подтверждённые коды причин решения.\"\n          },\n          \"disclaimer\": {\n            \"type\": \"string\",\n            \"title\": \"Disclaimer\",\n            \"description\": \"Поле сохранено для совместимости клиентских интеграций.\",\n            \"default\": \"\"\n          }\n        },\n        \"additionalProperties\": false,\n        \"type\": \"object\",\n        \"required\": [\n          \"dialog_id\",\n          \"explanation\",\n          \"official_reasons_provided\"\n        ],\n        \"title\": \"ExplanationResponse\",\n        \"example\": {\n          \"dialog_id\": \"8f9b2d1f-54d8-4668-9011-123456789abc\",\n          \"disclaimer\": \"\",\n          \"explanation\": \"При анализе анкеты наибольшее внимание привлекли сведения об использовании кредитного лимита. Это фактор оценки анкеты, а не подтверждённая причина решения банка.\",\n          \"official_reasons_provided\": false\n        }\n      },\n      \"HTTPValidationError\": {\n        \"properties\": {\n          \"detail\": {\n            \"items\": {\n              \"$ref\": \"#/components/schemas/ValidationError\"\n            },\n            \"type\": \"array\",\n            \"title\": \"Detail\"\n          }\n        },\n        \"type\": \"object\",\n        \"title\": \"HTTPValidationError\"\n      },\n      \"ValidationError\": {\n        \"properties\": {\n          \"loc\": {\n            \"items\": {\n              \"anyOf\": [\n                {\n                  \"type\": \"string\"\n                },\n                {\n                  \"type\": \"integer\"\n                }\n              ]\n            },\n            \"type\": \"array\",\n            \"title\": \"Location\"\n          },\n          \"msg\": {\n            \"type\": \"string\",\n            \"title\": \"Message\"\n          },\n          \"type\": {\n            \"type\": \"string\",\n            \"title\": \"Error Type\"\n          },\n          \"input\": {\n            \"title\": \"Input\"\n          },\n          \"ctx\": {\n            \"type\": \"object\",\n            \"title\": \"Context\"\n          }\n        },\n        \"type\": \"object\",\n        \"required\": [\n          \"loc\",\n          \"msg\",\n          \"type\"\n        ],\n        \"title\": \"ValidationError\"\n      }\n    },\n    \"securitySchemes\": {\n      \"BankApiKey\": {\n        \"type\": \"apiKey\",\n        \"in\": \"header\",\n        \"name\": \"X-Bank-API-Key\",\n        \"description\": \"Индивидуальный API-ключ организации. Требуется для каждого метода основного API CreditShield.\"\n      }\n    }\n  },\n  \"x-creditshield-contract-kind\": \"core-decision-and-dialogue-api\",\n  \"x-creditshield-release-boundary\": \"This contract documents only the CreditShield decision-explanation engine and customer dialogue. Website cabinet services are private application routes and are intentionally excluded.\"\n}";
  let contract = JSON.parse(CONTRACT_RAW);
  let operations = [];
  let operationById = new Map();
  let schemaEntries = [];
  let instanceNumber = 0;

  const LANGUAGES = ['JSON', 'cURL', 'Python', 'Node.js'];
  const TYPE_LABELS = { string: 'строка', number: 'число', integer: 'целое число', boolean: 'логическое значение', object: 'объект', array: 'массив', null: 'null' };
  const TAG_LABELS = {
    'bank-integration': 'Банковская интеграция',
    'customer-dialogue': 'Диалог с клиентом',
    explanations: 'Анализ анкеты'
  };
  const FIELD_LABELS = {
    features: 'Признаки анкеты', official_reason_codes: 'Официальные причины банка',
    dialog_id: 'Идентификатор диалога', feature_changes: 'Изменения признаков', message: 'Сообщение клиента',
    answer: 'Ответ', scenario_updated: 'Обновлён ли сценарий', explanation: 'Объяснение',
    official_reasons_provided: 'Переданы ли официальные причины', disclaimer: 'Дополнительное пояснение',
    DebtRatio: 'Коэффициент долговой нагрузки', MonthlyIncome: 'Ежемесячный доход',
    NumberOfDependents: 'Количество иждивенцев', NumberOfOpenCreditLinesAndLoans: 'Открытые кредитные линии и займы',
    'NumberOfTime30-59DaysPastDueNotWorse': 'Просрочки от 30 до 59 дней',
    'NumberOfTime60-89DaysPastDueNotWorse': 'Просрочки от 60 до 89 дней',
    NumberOfTimes90DaysLate: 'Просрочки от 90 дней', NumberRealEstateLoansOrLines: 'Кредиты на недвижимость',
    RevolvingUtilizationOfUnsecuredLines: 'Использование необеспеченного кредитного лимита', age: 'Возраст'
  };
  const SCHEMA_LABELS = {
    CustomerFeatures: 'Признаки анкеты', BankReasonCode: 'Категория официальной причины',
    BankExplainRequest: 'Запрос банковского объяснения', ExplainRequest: 'Запрос анализа анкеты',
    ChatRequest: 'Запрос диалога', ExplanationResponse: 'Ответ с объяснением', ChatResponse: 'Ответ диалога',
    HTTPValidationError: 'Ошибка проверки запроса', ValidationError: 'Описание ошибки проверки'
  };
  const CONSTRAINT_LABELS = {
    format: 'Формат', minimum: 'Минимум', maximum: 'Максимум', exclusiveMinimum: 'Строго больше',
    exclusiveMaximum: 'Строго меньше', minLength: 'Минимальная длина', maxLength: 'Максимальная длина',
    minItems: 'Минимум элементов', maxItems: 'Максимум элементов', pattern: 'Шаблон'
  };
  const FIELD_DESCRIPTIONS = {
    DebtRatio: 'Соотношение долговых обязательств и дохода.',
    MonthlyIncome: 'Ежемесячный доход; валюта определяется источником данных.',
    NumberOfDependents: 'Количество иждивенцев.',
    NumberOfOpenCreditLinesAndLoans: 'Количество открытых кредитных линий и займов.',
    'NumberOfTime30-59DaysPastDueNotWorse': 'Количество просрочек от 30 до 59 дней.',
    'NumberOfTime60-89DaysPastDueNotWorse': 'Количество просрочек от 60 до 89 дней.',
    NumberOfTimes90DaysLate: 'Количество просрочек от 90 дней.',
    NumberRealEstateLoansOrLines: 'Количество кредитов на недвижимость.',
    RevolvingUtilizationOfUnsecuredLines: 'Доля использованного необеспеченного возобновляемого кредитного лимита.',
    age: 'Возраст в годах.',
    official_reason_codes: 'Нормализованные категории подтверждённых причин, переданные банком.'
  };

  const state = {
    page: 'intro', operationId: null, schemaName: 'CustomerFeatures',
    language: 'cURL', responseCode: {}, currentStep: 2,
    sidebarOpen: false, groupOpen: { start: true, methods: true, reference: true },
    wrap: { request: true, response: true }, dialogCode: '', dialogTitle: ''
  };

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  }
  function pretty(value) { return JSON.stringify(value, null, 2); }
  function safeJson(value) { try { return JSON.stringify(value); } catch { return ''; } }
  function schemaType(schema) {
    if (!schema) return 'не указан';
    if (schema.type) return (Array.isArray(schema.type) ? schema.type : [schema.type]).map((v) => TYPE_LABELS[v] || v).join(' | ');
    if (schema.anyOf) return schema.anyOf.map(schemaType).join(' | ');
    if (schema.oneOf) return schema.oneOf.map(schemaType).join(' или ');
    if (schema.allOf) return schema.allOf.map(schemaType).join(' + ');
    if (schema.enum) return 'перечисление';
    return 'объект';
  }
  function resolveRef(value, spec = contract, seen = []) {
    if (!value || typeof value !== 'object') return value;
    if (value.$ref && value.$ref.startsWith('#/components/')) {
      if (seen.includes(value.$ref)) return { type: 'object', title: 'Вложенная схема' };
      let target = spec;
      for (const part of value.$ref.slice(2).split('/')) target = target && target[part];
      return target ? resolveRef(target, spec, [...seen, value.$ref]) : {};
    }
    if (Array.isArray(value)) return value.map((item) => resolveRef(item, spec, seen));
    const result = {};
    Object.keys(value).forEach((key) => { result[key] = resolveRef(value[key], spec, seen); });
    return result;
  }
  function operationRows(spec = contract) {
    const rows = [];
    Object.entries(spec.paths || {}).forEach(([path, pathItem]) => {
      Object.entries(pathItem || {}).forEach(([method, raw]) => {
        if (!['get', 'post', 'put', 'patch', 'delete'].includes(method.toLowerCase())) return;
        rows.push({
          id: raw.operationId || `${method}_${path}`, path, method: method.toUpperCase(),
          summary: raw.summary || raw.operationId || path, description: raw.description || '',
          tags: raw.tags || [], raw, security: raw.security !== undefined ? raw.security : (spec.security || []),
          parameters: (raw.parameters || []).map((p) => resolveRef(p, spec)),
          requestBody: raw.requestBody ? resolveRef(raw.requestBody, spec) : null,
          responses: Object.entries(raw.responses || {}).map(([code, value]) => ({ code, ...resolveRef(value, spec) }))
        });
      });
    });
    const order = ['/api/v1/bank/explain', '/api/v1/chat', '/api/v1/explain'];
    return rows.sort((a, b) => {
      const ai = order.indexOf(a.path), bi = order.indexOf(b.path);
      return (ai < 0 ? order.length : ai) - (bi < 0 ? order.length : bi);
    });
  }
  function refreshContract(spec) {
    contract = spec;
    operations = operationRows(spec);
    operationById = new Map(operations.map((op) => [op.id, op]));
    schemaEntries = Object.entries(spec.components?.schemas || {});
    if (!state.operationId || !operationById.has(state.operationId)) state.operationId = operations[0]?.id || null;
  }
  refreshContract(contract);

  function operationByPath(path) { return operations.find((op) => op.path === path); }
  function responseShape(response) {
    const content = response?.content || {};
    const item = content['application/json'] || Object.values(content)[0];
    return item?.schema ? resolveRef(item.schema) : null;
  }
  function requestSchema(operation) {
    const content = operation?.requestBody?.content || {};
    const item = content['application/json'] || Object.values(content)[0];
    return item?.schema ? resolveRef(item.schema) : null;
  }
  function requestExample(operation) {
    if (!operation?.requestBody) return null;
    const content = operation.requestBody.content || {};
    for (const media of Object.values(content)) {
      if (media.examples) {
        const first = Object.values(media.examples)[0];
        if (first?.value !== undefined) return resolveRef(first.value);
      }
      if (media.example !== undefined) return resolveRef(media.example);
      const schema = media.schema ? resolveRef(media.schema) : null;
      if (schema?.example !== undefined) return schema.example;
    }
    return null;
  }
  function responseExample(operation, response) {
    const content = response?.content || {};
    for (const media of Object.values(content)) {
      if (media.examples) {
        const first = Object.values(media.examples)[0];
        if (first?.value !== undefined) return resolveRef(first.value);
      }
      if (media.example !== undefined) return resolveRef(media.example);
      const schema = media.schema ? resolveRef(media.schema) : null;
      if (schema?.example !== undefined) return schema.example;
    }
    return null;
  }
  function successfulResponses(operation) { return operation.responses.filter((item) => /^2\d\d$/.test(item.code)); }
  function errorResponses() {
    const map = new Map();
    operations.forEach((op) => op.responses.filter((r) => /^4\d\d$|^5\d\d$/.test(r.code)).forEach((r) => {
      if (!map.has(r.code)) map.set(r.code, { ...r, methods: [] });
      map.get(r.code).methods.push(op);
    }));
    return [...map.values()].sort((a, b) => Number(a.code) - Number(b.code));
  }
  function sampleAt(value, name) { return value && typeof value === 'object' && Object.prototype.hasOwnProperty.call(value, name) ? value[name] : undefined; }
  function exampleFor(schema, value) {
    if (value !== undefined) return value;
    if (schema?.example !== undefined) return schema.example;
    if (schema?.default !== undefined) return schema.default;
    if (schema?.const !== undefined) return schema.const;
    return undefined;
  }
  function constraintsFor(schema) {
    const targets = schema?.anyOf ? schema.anyOf : [schema || {}];
    const result = [];
    Object.entries(CONSTRAINT_LABELS).forEach(([key, label]) => {
      const values = targets.filter((item) => item && item[key] !== undefined).map((item) => item[key]);
      if (values.length) result.push(`${label}: ${values.join(' / ')}`);
    });
    if (schema?.enum) result.push(`Допустимые значения: ${schema.enum.join(', ')}`);
    if (schema?.const !== undefined) result.push(`Фиксированное значение: ${JSON.stringify(schema.const)}`);
    return result;
  }
  function propertyDescription(name, schema) { return FIELD_DESCRIPTIONS[name] || schema?.description || ''; }
  function renderField(name, rawSchema, value, spec = contract, required = false, depth = 0) {
    const schema = resolveRef(rawSchema, spec);
    const title = FIELD_LABELS[name] || SCHEMA_LABELS[schema.title] || '';
    const description = propertyDescription(name, schema);
    const example = exampleFor(schema, value);
    const constraints = constraintsFor(schema);
    const nested = schema.type === 'object' || schema.properties || schema.allOf;
    const array = schema.type === 'array' || schema.items;
    const requiredBadge = required ? '<span class="cs-field-required">Обязательное</span>' : '<span class="cs-field-optional">Необязательное</span>';
    if (nested && depth < 4) {
      return `<details class="cs-schema-nested" ${name === 'features' ? 'open' : ''}><summary><span><code>${esc(name)}</code>${title ? `<small>${esc(title)}</small>` : ''}</span><span class="cs-schema-type">объект</span>${requiredBadge}<span class="cs-schema-chevron" aria-hidden="true">⌄</span></summary><div class="cs-schema-children">${renderFields(schema, example, spec, depth + 1)}</div></details>`;
    }
    return `<div class="cs-schema-field"><div class="cs-schema-field-head"><code>${esc(name)}</code><span class="cs-schema-type">${esc(schemaType(schema))}</span>${requiredBadge}</div>${title && title !== name ? `<div class="cs-schema-field-title">${esc(title)}</div>` : ''}${description ? `<p>${esc(description)}</p>` : ''}${schema.items?.enum ? `<div class="cs-schema-values">${schema.items.enum.map((v) => `<code>${esc(v)}</code>`).join('')}</div>` : ''}${schema.enum ? `<div class="cs-schema-values">${schema.enum.map((v) => `<code>${esc(v)}</code>`).join('')}</div>` : ''}${constraints.length ? `<small class="cs-schema-constraints">${constraints.map(esc).join(' · ')}</small>` : ''}${example !== undefined ? `<div class="cs-schema-example"><span>Пример</span><code>${esc(typeof example === 'object' ? pretty(example) : String(example))}</code></div>` : ''}</div>`;
  }
  function renderFields(schema, sample, spec = contract, depth = 0) {
    if (!schema) return '<p class="cs-muted">Поля не описаны в спецификации.</p>';
    const resolved = resolveRef(schema, spec);
    if (resolved.anyOf || resolved.oneOf) {
      const variants = resolved.anyOf || resolved.oneOf;
      return variants.map((item, index) => `<div class="cs-schema-variant"><span>Вариант ${index + 1}</span>${renderFields(item, sample, spec, depth + 1)}</div>`).join('');
    }
    if (resolved.enum) return `<div class="cs-schema-values">${resolved.enum.map((v) => `<code>${esc(v)}</code>`).join('')}</div>`;
    const properties = resolved.properties || {};
    const required = new Set(resolved.required || []);
    const rows = Object.entries(properties).map(([name, property]) => renderField(name, property, sampleAt(sample, name), spec, required.has(name), depth));
    if (resolved.items) rows.push(renderField('Элемент массива', resolved.items, undefined, spec, false, depth));
    if (resolved.allOf) resolved.allOf.forEach((part) => rows.push(renderFields(part, sample, spec, depth + 1)));
    if (rows.length) return `<div class="cs-schema-fields">${rows.join('')}</div>`;
    if (resolved.additionalProperties && typeof resolved.additionalProperties === 'object') {
      const valueSchema = resolveRef(resolved.additionalProperties, spec);
      return `<div class="cs-schema-map"><span>Ключ</span><code>название признака</code><span>Значение</span><code>${esc(schemaType(valueSchema))}</code>${valueSchema.description ? `<p>${esc(valueSchema.description)}</p>` : ''}</div>`;
    }
    return '<p class="cs-muted">Структура не содержит дополнительных полей.</p>';
  }
  function escCode(code) { return String(code == null ? '' : code).replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' })[c]); }
  function highlightCode(code, language = 'JSON') {
    const source = escCode(code);
    const keywords = {
      Python: new Set(['import', 'from', 'as', 'if', 'else', 'elif', 'for', 'in', 'return', 'raise', 'with', 'try', 'except', 'class', 'def', 'await', 'async', 'not', 'and', 'or', 'True', 'False', 'None']),
      'Node.js': new Set(['const', 'let', 'var', 'if', 'else', 'return', 'throw', 'new', 'await', 'async', 'function', 'try', 'catch', 'import', 'from', 'export', 'true', 'false', 'null']),
      Shell: new Set(['export', 'unset', 'if', 'then', 'else', 'fi', 'curl']),
      cURL: new Set(['curl'])
    }[language] || new Set();
    return source.replace(/("(?:\\.|[^"\\])*"\s*:)|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|\b(true|false|null|undefined|True|False|None)\b|\b(-?\d+(?:\.\d+)?)\b|(\$[A-Z_][A-Z0-9_]*)|(--[a-zA-Z][a-zA-Z0-9-]*)|\b([A-Za-z_][A-Za-z0-9_]*)\b/g, (match, key, string, bool, number, env, flag, word) => {
      if (key) return `<span class="tok-key">${key}</span>`;
      if (string) return `<span class="tok-string">${string}</span>`;
      if (bool) return `<span class="tok-literal">${bool}</span>`;
      if (number) return `<span class="tok-number">${number}</span>`;
      if (env) return `<span class="tok-env">${env}</span>`;
      if (flag) return `<span class="tok-flag">${flag}</span>`;
      if (word && keywords.has(word)) return `<span class="tok-keyword">${word}</span>`;
      return match;
    });
  }
  function codeWindow(code, key, language = 'JSON', nowrap = false) {
    const lines = String(code || '').split('\n');
    const rows = lines.map((line, index) => `<span class="cs-code-row"><span class="cs-code-number" aria-hidden="true">${index + 1}</span><span class="cs-code-line">${highlightCode(line || ' ', language)}</span></span>`).join('');
    return `<div class="cs-code-window ${nowrap ? 'is-nowrap' : ''}" data-code-window="${esc(key)}"><pre tabindex="0"><code>${rows}</code></pre></div>`;
  }
  function securityFor(operation) {
    const required = operation.security || [];
    return required.flatMap((entry) => Object.keys(entry || {}).map((name) => ({ name, scheme: contract.components?.securitySchemes?.[name] || {} })));
  }
  function snippetsFor(operation, sample, language) {
    if (!operation) return '';
    const payload = sample === undefined ? requestExample(operation) : sample;
    const path = operation.path;
    const security = securityFor(operation);
    const headers = {};
    security.forEach(({ scheme }) => { if (scheme.type === 'apiKey' && scheme.in === 'header') headers[scheme.name] = scheme.name === 'X-Bank-API-Key' ? '$CREDITSHIELD_BANK_API_KEY' : `<${scheme.name}>`; });
    if (language === 'JSON') return payload === null ? 'Для этой операции тело запроса не определено.' : pretty(payload);
    if (language === 'cURL') {
      const parts = [`curl --request ${operation.method} \\\n  --url "${'${CREDITSHIELD_API_BASE_URL%/}' + path}"`];
      parts.push('  --header "Content-Type: application/json"');
      Object.entries(headers).forEach(([name, value]) => parts.push(`  --header "${name}: ${value}"`));
      if (payload !== null) parts.push(`  --data-binary @- <<JSON\n${pretty(payload)}\nJSON`);
      return parts.join(' \\\n');
    }
    if (language === 'Python') {
      const headerRows = ['"Content-Type": "application/json"'];
      security.forEach(({ scheme }) => {
        if (scheme.type === 'apiKey' && scheme.in === 'header') headerRows.push(`${JSON.stringify(scheme.name)}: os.environ["CREDITSHIELD_BANK_API_KEY"]`);
      });
      const headerCode = `{\n${headerRows.map((row) => `  ${row}`).join(',\n')}\n}`;
      const body = payload === null ? '' : `\npayload = ${pretty(payload).replace(/^/gm, '    ').trimStart()}`;
      return `import os\nimport requests\n\napi_base = os.environ["CREDITSHIELD_API_BASE_URL"].rstrip("/")\nheaders = ${headerCode}${body}\n\nresponse = requests.${operation.method.toLowerCase()}(\n    api_base + ${JSON.stringify(path)},\n    headers=headers,${payload === null ? '' : '\n    json=payload,'}\n    timeout=15,\n)\nresponse.raise_for_status()\nprint(response.json())`;
    }
    const headerRows = ['"Content-Type": "application/json"'];
    security.forEach(({ scheme }) => {
      if (scheme.type === 'apiKey' && scheme.in === 'header') headerRows.push(`${JSON.stringify(scheme.name)}: process.env.CREDITSHIELD_BANK_API_KEY`);
    });
    const headerCode = `{\n${headerRows.map((row) => `  ${row}`).join(',\n')}\n}`;
    return `const apiBase = process.env.CREDITSHIELD_API_BASE_URL.replace(/\\/$/, "");\nconst headers = ${headerCode};${payload === null ? '' : `\nconst payload = ${pretty(payload)};`}\n\nconst response = await fetch(apiBase + ${JSON.stringify(path)}, {\n  method: ${JSON.stringify(operation.method)},\n  headers,${payload === null ? '' : '\n  body: JSON.stringify(payload),'}\n});\n\nif (!response.ok) throw new Error("HTTP " + response.status);\nconsole.log(await response.json());`;
  }
  function apiVersionLabel() { return `v${contract.info?.version || '1'}`; }
  function methodDestination(id) { return `method/${encodeURIComponent(id)}`; }
  function findHashPage() {
    const hash = decodeURIComponent((location.hash || '').replace(/^#\/?/, ''));
    if (!hash) return { page: 'intro' };
    const [page, ...rest] = hash.split('/');
    if (page === 'method' && rest.length) return { page: 'method', id: rest.join('/') };
    if (page === 'schema' && rest.length) return { page: 'schema', name: rest.join('/') };
    return { page: ['intro', 'quickstart', 'auth', 'schemas', 'errors', 'limits', 'openapi'].includes(page) ? page : 'intro' };
  }
  function navItem(destination, text, active, icon = '') {
    return `<a class="cs-nav-item ${active ? 'is-active' : ''}" href="#${destination}" data-go="${destination}" ${active ? 'aria-current="page"' : ''}>${icon ? `<span class="cs-nav-icon" aria-hidden="true">${icon}</span>` : ''}<span>${text}</span></a>`;
  }
  function groupMarkup(title, key, content, open = true) {
    const expanded = state.groupOpen[key] !== undefined ? state.groupOpen[key] : open;
    return `<details class="cs-nav-group" data-nav-group="${key}" ${expanded ? 'open' : ''}><summary>${title}<span aria-hidden="true">⌄</span></summary><div class="cs-nav-group-items">${content}</div></details>`;
  }
  function sidebarMarkup() {
    const current = state.page === 'method' ? methodDestination(state.operationId) : state.page === 'schema' ? `schema/${state.schemaName}` : state.page;
    const methods = operations.map((op) => `<a class="cs-nav-method ${state.page === 'method' && state.operationId === op.id ? 'is-active' : ''}" href="#${methodDestination(op.id)}" data-go="${methodDestination(op.id)}" ${state.page === 'method' && state.operationId === op.id ? 'aria-current="page"' : ''}><span class="cs-nav-http">${esc(op.method)}</span><span><strong>${esc(op.summary)}</strong><small>${esc(op.path)}</small></span></a>`).join('');
    const schemas = schemaEntries.filter(([name]) => !['HTTPValidationError', 'ValidationError'].includes(name));
    return `${groupMarkup('НАЧАЛО РАБОТЫ', 'start', navItem('intro', 'Введение', state.page === 'intro') + navItem('quickstart', 'Быстрый старт', state.page === 'quickstart') + navItem('auth', 'Аутентификация', state.page === 'auth'))}${groupMarkup('МЕТОДЫ API', 'methods', methods)}${groupMarkup('СПРАВОЧНИК', 'reference', navItem('schemas', 'Структуры данных', state.page === 'schemas' || state.page === 'schema') + navItem('errors', 'Коды ошибок', state.page === 'errors') + navItem('openapi', 'Спецификация OpenAPI', state.page === 'openapi') + (operations.some((op) => op.responses.some((r) => r.code === '429')) ? navItem('limits', 'Ограничения API', state.page === 'limits') : ''))}`;
  }
  function shellMarkup(instanceId) {
    return `<div class="cs-docs-app">
      <header class="cs-docs-topbar">
        <div class="cs-topbar-brand"><button type="button" class="cs-sidebar-toggle" data-sidebar-toggle aria-label="Открыть навигацию">☰</button><a href="#intro" data-go="intro" class="cs-brand-link" aria-label="CreditShield — документация"><img src="/agent-deliverables/08-api-docs/assets/logo.svg" alt="CreditShield" width="168" height="32"></a><span class="cs-brand-divider"></span><span class="cs-brand-title">Документация</span><span class="cs-api-version">${esc(apiVersionLabel())}</span></div>
        <div class="cs-global-search-wrap"><label class="cs-global-search" for="${instanceId}-search"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.8" cy="10.8" r="6.8"></circle><path d="m16 16 5 5"></path></svg><input id="${instanceId}-search" data-search-input type="search" placeholder="Поиск по документации" autocomplete="off" aria-label="Поиск по документации"><kbd>Ctrl / ⌘ K</kbd></label><div class="cs-search-results" data-search-results hidden></div></div>
        <div class="cs-topbar-actions"><button type="button" class="cs-topbar-link" data-download-openapi>↓ <span>OpenAPI JSON</span></button><a class="cs-topbar-login" href="/login">Личный кабинет <span aria-hidden="true">↗</span></a></div>
      </header>
      <div class="cs-docs-layout"><aside class="cs-docs-sidebar" data-sidebar aria-label="Навигация по документации"><div class="cs-sidebar-mobile-head"><strong>Разделы документации</strong><button type="button" data-sidebar-close aria-label="Закрыть навигацию">×</button></div><nav class="cs-sidebar-nav" data-sidebar-nav>${sidebarMarkup()}</nav></aside><button type="button" class="cs-sidebar-backdrop" data-sidebar-close aria-label="Закрыть навигацию"></button>
        <main class="cs-docs-main" id="docs-main"><div class="cs-docs-content" data-main-view tabindex="-1"></div></main>
        <aside class="cs-docs-code-rail" data-code-rail aria-label="Примеры запросов и ответов"></aside>
      </div>
      <div class="cs-docs-live" data-live role="status" aria-live="polite" aria-atomic="true"></div>
      <dialog class="cs-code-dialog" data-code-dialog><div class="cs-dialog-head"><strong data-dialog-title>Пример кода</strong><div><button type="button" data-dialog-copy>Копировать</button><button type="button" data-dialog-close aria-label="Закрыть">×</button></div></div><div class="cs-dialog-code" data-dialog-code></div></dialog>
      <dialog class="cs-copy-dialog" data-copy-dialog><form method="dialog"><button class="cs-dialog-x" aria-label="Закрыть">×</button></form><h3>Скопируйте текст вручную</h3><p>Автоматическое копирование недоступно. Выделите текст и скопируйте его.</p><textarea data-copy-fallback readonly rows="8"></textarea></dialog>
    </div>`;
  }

  function heading(breadcrumbs, title, lead = '') {
    return `<div class="cs-page-heading"><div class="cs-breadcrumbs">${breadcrumbs.map((item) => `<span>${esc(item)}</span>`).join('<i>/</i>')}</div><h1>${esc(title)}</h1>${lead ? `<p class="cs-page-lead">${esc(lead)}</p>` : ''}</div>`;
  }
  function introMarkup() {
    const bank = operationByPath('/api/v1/bank/explain');
    const chat = operationByPath('/api/v1/chat');
    const explain = operationByPath('/api/v1/explain');
    const capabilities = [
      { number: '01', title: 'Объяснение решения банка', text: 'Понятное объяснение на основе переданных банком официальных причин и данных анкеты.', operation: bank },
      { number: '02', title: 'Диалог с клиентом', text: 'Ответы на уточняющие вопросы с сохранением контекста обращения.', operation: chat },
      { number: '03', title: 'Анализ анкеты', text: 'Интерпретация факторов модели риска с указанием ограничений.', operation: explain }
    ].filter((item) => item.operation);
    return `${heading(['Документация'], 'Документация CreditShield API', 'Интегрируйте объяснение кредитных решений и диалог с клиентами в приложение вашего банка или МФО.')}
      <section class="cs-capabilities" aria-label="Возможности API">${capabilities.map((item) => `<article class="cs-capability"><span class="cs-capability-number">${item.number}</span><div><h2>${esc(item.title)}</h2><p>${esc(item.text)}</p><a href="#${methodDestination(item.operation.id)}" data-go="${methodDestination(item.operation.id)}">Открыть метод <span aria-hidden="true">→</span></a></div></article>`).join('')}</section>
      <div class="cs-intro-actions"><a class="cs-primary-button" href="#quickstart" data-go="quickstart">Начать интеграцию <span aria-hidden="true">→</span></a><a class="cs-secondary-link" href="#auth" data-go="auth">Об аутентификации</a></div>
      <section class="cs-intro-first-request"><div><span class="cs-section-overline">ПЕРВЫЙ ЗАПРОС</span><h2>Начните с банковского объяснения</h2><p>Передайте признаки анкеты и нормализованные официальные причины. В ответе появится идентификатор для продолжения диалога.</p></div><a href="#${bank ? methodDestination(bank.id) : 'quickstart'}" data-go="${bank ? methodDestination(bank.id) : 'quickstart'}">${bank ? esc(bank.path) : 'Быстрый старт'} <span aria-hidden="true">↗</span></a></section>`;
  }
  function quickSteps() {
    const bank = operationByPath('/api/v1/bank/explain');
    const chat = operationByPath('/api/v1/chat');
    const bankRequest = requestExample(bank) || {};
    const bankResponse = bank?.responses.find((r) => r.code === '200');
    const response = bankResponse ? responseExample(bank, bankResponse) : null;
    const chatRequest = requestExample(chat) || {};
    const chatResponse = chat?.responses.find((r) => r.code === '200');
    return [
      { title: 'Получите ключ интеграции', text: 'Создайте индивидуальный API-ключ в личном кабинете организации и сохраните его в защищённом хранилище сервера.', code: 'export CREDITSHIELD_BANK_API_KEY="<ваш ключ интеграции>"', language: 'Shell', kind: 'setup' },
      { title: 'Настройте базовый адрес', text: 'Укажите адрес API, предоставленный для вашей интеграции. Не фиксируйте адрес сервиса в исходном коде клиента.', code: 'export CREDITSHIELD_API_BASE_URL="<базовый адрес API>"', language: 'Shell', kind: 'setup' },
      { title: 'Отправьте первый запрос', text: 'Передайте признаки анкеты и нормализованные категории официальных причин. Все методы API требуют один и тот же заголовок X-Bank-API-Key.', operation: bank, request: bankRequest, response: response, kind: 'request' },
      { title: 'Получите объяснение и dialog_id', text: 'Успешный ответ содержит текст объяснения и идентификатор диалога. Сохраните dialog_id для последующих сообщений.', operation: bank, request: response, response: response, kind: 'response' },
      { title: 'Продолжите диалог', text: 'Передайте полученный dialog_id, сообщение клиента и тот же API-ключ организации. Ответ относится к тому же диалогу и сохраняет контекст.', operation: chat, request: chatRequest, response: chatResponse ? responseExample(chat, chatResponse) : null, kind: 'request' }
    ];
  }
  function quickstartMarkup() {
    const steps = quickSteps();
    return `${heading(['Начало работы'], 'Быстрый старт', 'Пять шагов от настройки подключения до диалога с клиентом.')}
      <div class="cs-quickstart-steps">${steps.map((step, index) => `<article class="cs-quickstep" data-quickstep="${index}" id="quickstep-${index + 1}"><div class="cs-quickstep-number">${String(index + 1).padStart(2, '0')}</div><div class="cs-quickstep-copy"><h2>${esc(step.title)}</h2><p>${esc(step.text)}</p>${step.operation ? `<a href="#${methodDestination(step.operation.id)}" data-go="${methodDestination(step.operation.id)}">${esc(step.operation.method)} ${esc(step.operation.path)} ↗</a>` : ''}<button type="button" class="cs-next-step" data-next-step="${Math.min(index + 1, 4)}" ${index === 4 ? 'hidden' : ''}>Следующий шаг <span aria-hidden="true">→</span></button></div></article>`).join('')}</div>
      <div class="cs-quickstart-note"><strong>Важно об официальных причинах</strong><p>Официальные причины решения поступают от банка через <code>official_reason_codes</code>. Факторы модели помогают объяснить анкету, но не являются причинами решения банка.</p></div>`;
  }
  function authMarkup() {
    const schemes = contract.components?.securitySchemes || {};
    const scheme = schemes.BankApiKey || Object.values(schemes)[0] || {};
    const headerName = scheme.name || 'X-Bank-API-Key';
    const headerValue = `${headerName}: $CREDITSHIELD_BANK_API_KEY`;
    return `${heading(['Начало работы'], 'Аутентификация', 'Каждый запрос к основному API CreditShield должен содержать действующий ключ организации.')}
      <section class="cs-auth-section"><h2>Индивидуальный API-ключ</h2><p>Создайте ключ в <a href="/api-keys">разделе «API-ключи» личного кабинета</a>. Один и тот же ключ используется для создания объяснения, банковского объяснения и продолжения диалога.</p><div class="cs-auth-header"><span>Заголовок каждого запроса</span><code>${esc(headerValue)}</code><button type="button" data-copy-raw="${esc(headerValue)}">Копировать</button></div><div class="cs-auth-warning"><strong>Храните ключ в секрете</strong><p>Передавайте его только с серверной части через переменную окружения или защищённое хранилище. Не помещайте ключ в браузерный код, мобильное приложение, URL или журналы.</p></div></section>
      <section class="cs-auth-section"><h2>Защищённые методы</h2><p>Для всех операций ниже требуется заголовок <code>${esc(headerName)}</code>.</p><div class="cs-auth-methods">${operations.map((op) => { const secured = securityFor(op).length > 0; return `<div><span class="cs-auth-method-state ${secured ? 'is-required' : ''}">${secured ? 'Ключ обязателен' : 'Не указан в контракте'}</span><a href="#${methodDestination(op.id)}" data-go="${methodDestination(op.id)}">${esc(op.method)} ${esc(op.path)} ↗</a></div>`; }).join('')}</div></section>
      <details class="cs-technical-details"><summary>Техническая схема авторизации</summary><pre>${esc(pretty(scheme))}</pre></details>`;
  }
  function methodMarkup(operation) {
    const auth = securityFor(operation);
    const schema = requestSchema(operation);
    const sample = requestExample(operation);
    const content = operation.requestBody?.content || {};
    const media = content['application/json'] || Object.values(content)[0];
    const requestRequired = operation.requestBody?.required;
    const responses = operation.responses;
    const related = operations.filter((op) => op.id !== operation.id && (op.tags.some((tag) => operation.tags.includes(tag)) || op.path === '/api/v1/chat' || operation.path === '/api/v1/chat')).slice(0, 3);
    const params = operation.parameters || [];
    return `${heading(['Методы API'], operation.summary, operation.description)}
      <div class="cs-endpoint-bar"><span class="cs-endpoint-method">${esc(operation.method)}</span><code>${esc(operation.path)}</code><button type="button" data-copy-raw="${esc(operation.path)}" aria-label="Копировать адрес метода">Копировать путь</button></div>
      ${auth.length ? `<section class="cs-method-block"><h2>Авторизация</h2><p>Метод требует ключ интеграции в заголовке <code>${esc(auth[0].scheme.name || 'X-Bank-API-Key')}</code>.</p></section>` : ''}
      ${params.length ? `<section class="cs-method-block"><h2>Параметры запроса</h2><div class="cs-schema-fields">${params.map((p) => `<div class="cs-schema-field"><div class="cs-schema-field-head"><code>${esc(p.name)}</code><span class="cs-schema-type">${esc(p.in || 'параметр')}</span>${p.required ? '<span class="cs-field-required">Обязательный</span>' : '<span class="cs-field-optional">Необязательный</span>'}</div><p>${esc(p.description || '')}</p>${p.schema ? `<small class="cs-schema-constraints">${esc(schemaType(p.schema))} ${constraintsFor(p.schema).map(esc).join(' · ')}</small>` : ''}</div>`).join('')}</div></section>` : ''}
      ${operation.requestBody ? `<section class="cs-method-block"><div class="cs-section-heading-row"><h2>Тело запроса</h2><span>${requestRequired ? 'Обязательное' : 'Необязательное'} · ${esc(Object.keys(content)[0] || 'application/json')}</span></div>${schema ? renderFields(schema, sample) : '<p class="cs-muted">Схема тела запроса не определена.</p>'}</section>` : ''}
      <section class="cs-method-block"><h2>Ответы</h2><div class="cs-response-table">${responses.map((response) => { const shape = responseShape(response); return `<article class="cs-response-row"><strong class="${response.code.startsWith('2') ? 'is-success' : 'is-error'}">${esc(response.code)}</strong><div><p>${esc(response.description === 'Validation Error' ? 'Ошибка проверки данных' : response.description === 'Successful Response' ? 'Успешный ответ' : response.description || 'Описание отсутствует.')}</p><small>${esc(shape ? schemaType(shape) : 'Описание формата отсутствует')}</small>${shape ? `<details class="cs-response-schema"><summary>Структура ответа</summary>${renderFields(shape, undefined)}</details>` : ''}</div></article>`; }).join('')}</div></section>
      ${related.length ? `<section class="cs-method-block cs-related-methods"><h2>Связанные методы</h2>${related.map((op) => `<a href="#${methodDestination(op.id)}" data-go="${methodDestination(op.id)}"><span class="cs-nav-http">${esc(op.method)}</span><span>${esc(op.summary)}<small>${esc(op.path)}</small></span><i>→</i></a>`).join('')}</section>` : ''}`;
  }
  function schemasMarkup() {
    const entries = schemaEntries.filter(([name]) => !['HTTPValidationError', 'ValidationError'].includes(name));
    return `${heading(['Справочник'], 'Структуры данных', 'Схемы и ограничения формируются из опубликованной спецификации OpenAPI.')}
      <div class="cs-schema-index">${entries.map(([name, schema]) => `<a href="#schema/${encodeURIComponent(name)}" data-go="schema/${encodeURIComponent(name)}"><span><strong>${esc(SCHEMA_LABELS[name] || schema.title || name)}</strong><small><code>${esc(name)}</code></small></span><span>${esc(schemaType(schema))} <i>→</i></span></a>`).join('')}</div>`;
  }
  function singleSchemaMarkup(name) {
    const schema = contract.components?.schemas?.[name];
    if (!schema) return schemasMarkup();
    const title = SCHEMA_LABELS[name] || schema.title || name;
    return `${heading(['Справочник', 'Структуры данных', title], title, schema.description || '')}<div class="cs-schema-meta"><code>${esc(name)}</code><span>${esc(schemaType(schema))}</span></div>${renderFields(schema, schema.example)}<a class="cs-back-link" href="#schemas" data-go="schemas">← Все структуры данных</a>`;
  }
  function errorsMarkup() {
    const errors = errorResponses();
    return `${heading(['Справочник'], 'Коды ошибок', 'Ответы об ошибках и их схемы берутся из OpenAPI для каждого метода.')}
      ${errors.length ? `<div class="cs-error-list">${errors.map((error) => `<article><div class="cs-error-status">${esc(error.code)}</div><div><h2>${esc(error.description === 'Validation Error' ? 'Ошибка проверки данных' : error.description || 'Ошибка API')}</h2><p>${esc(error.methods.map((op) => op.path).join(', '))}</p>${responseShape(error) ? `<details><summary>Структура ответа</summary>${renderFields(responseShape(error), null)}</details>` : ''}</div></article>`).join('')}</div>` : '<p class="cs-muted">Спецификация не содержит отдельных описаний ошибок.</p>'}`;
  }
  function openApiMarkup() {
    const info = contract.info || {};
    const metadata = [
      ['Название спецификации', info.title || '—'],
      ['Версия OpenAPI', contract.openapi || '—'],
      ['Базовый префикс', '/api/v1'],
      ['Схемы авторизации', Object.keys(contract.components?.securitySchemes || {}).join(', ') || 'Не определены']
    ];
    return `${heading(['Справочник'], 'Спецификация OpenAPI', 'Машиночитаемый контракт методов, параметров и форматов ответов.')}
      <div class="cs-openapi-meta"><div><span>Название спецификации</span><strong>${esc(info.title || 'CreditShield API')}</strong></div><div><span>Версия OpenAPI</span><strong>${esc(contract.openapi || '—')}</strong></div><div><span>Базовый префикс</span><strong><code>/api/v1</code></strong></div></div>
      <div class="cs-openapi-actions"><button type="button" class="cs-primary-button" data-download-openapi>Скачать OpenAPI JSON ↓</button><button type="button" class="cs-secondary-button" data-toggle-source>Показать исходный JSON</button></div>
      <details class="cs-openapi-source" data-openapi-source><summary>Исходный JSON спецификации</summary><div class="cs-source-toolbar"><span>creditshield-openapi.json</span><button type="button" data-copy-raw="${esc(pretty(contract))}">Копировать JSON</button></div>${codeWindow(pretty(contract), 'openapi-source', 'JSON', false)}</details>
      <details class="cs-technical-details"><summary>Техническая информация</summary><dl>${metadata.map(([label, value]) => `<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl></details>`;
  }
  function limitsMarkup() {
    return `${heading(['Справочник'], 'Ограничения API', 'Лимиты задаются отдельно для каждого API-ключа организации.')}
      <section class="cs-method-block">
        <h2>Частота запросов</h2>
        <div class="cs-schema-fields">
          <div class="cs-schema-field"><div class="cs-schema-field-head"><strong>Значение по умолчанию</strong></div><p>120 запросов в минуту на один API-ключ.</p></div>
          <div class="cs-schema-field"><div class="cs-schema-field-head"><strong>Настраиваемый диапазон</strong></div><p>От 1 до 10&nbsp;000 запросов в минуту. Значение задаётся при создании ключа и может быть изменено в разделе «API-ключи».</p></div>
          <div class="cs-schema-field"><div class="cs-schema-field-head"><strong>Окно подсчёта</strong></div><p>Сервис проверяет число запросов по ключу за предыдущие 60 секунд.</p></div>
        </div>
      </section>
      <section class="cs-method-block">
        <h2>Ответ 429 Too Many Requests</h2>
        <p>Когда лимит исчерпан, API возвращает HTTP <code>429</code>, сообщение «Превышен лимит запросов API-ключа» и заголовок <code>Retry-After: 60</code>.</p>
        <div class="cs-response-table"><article class="cs-response-row"><strong class="is-error">429</strong><div><p>Запрос отклонён из-за лимита API-ключа. Подождите не меньше количества секунд из <code>Retry-After</code>, затем повторите запрос.</p><small>Текущая реализация возвращает Retry-After: 60.</small></div></article></div>
      </section>
      <section class="cs-method-block">
        <h2>Безопасный повтор запроса</h2>
        <ol>
          <li>Для ответа 429 соблюдайте <code>Retry-After</code>; не отправляйте запросы в цикле до снятия ограничения.</li>
          <li>Не повторяйте автоматически POST-запрос после сетевого тайм-аута или потери ответа: методы создания объяснения и сообщения чата не принимают ключ идемпотентности, поэтому повтор может создать дубликат.</li>
          <li>После успешного объяснения сохраняйте <code>dialog_id</code> и используйте его для продолжения того же диалога.</li>
          <li>Не увеличивайте частоту повторов при 401, 403 или 422: сначала исправьте ключ, права, IP-ограничение либо тело запроса.</li>
        </ol>
      </section>
      <section class="cs-auth-warning"><strong>Важно</strong><p>Лимит применяется к каждому API-ключу отдельно. Учитывайте значение, настроенное именно для используемого ключа; 120 запросов в минуту — значение по умолчанию, а не гарантированная квота для каждого подключения.</p></section>`;
  }
  function renderPageContent() {
    const view = document.querySelector('[data-main-view]');
    let html = '';
    if (state.page === 'intro') html = introMarkup();
    else if (state.page === 'quickstart') html = quickstartMarkup();
    else if (state.page === 'auth') html = authMarkup();
    else if (state.page === 'method') html = operationById.has(state.operationId) ? methodMarkup(operationById.get(state.operationId)) : introMarkup();
    else if (state.page === 'schemas') html = schemasMarkup();
    else if (state.page === 'schema') html = singleSchemaMarkup(state.schemaName);
    else if (state.page === 'errors') html = errorsMarkup();
    else if (state.page === 'limits') html = limitsMarkup();
    else if (state.page === 'openapi') html = openApiMarkup();
    else html = introMarkup();
    view.innerHTML = html;
    renderCodeRail();
    updateNavigation();
    if (state.page === 'quickstart') observeQuickSteps();
    view.focus({ preventScroll: true });
  }
  function readRoute() {
    const route = findHashPage();
    state.page = route.page;
    if (route.id && operationById.has(route.id)) state.operationId = route.id;
    else if (route.page === 'method') state.page = 'intro';
    if (route.name && contract.components?.schemas?.[route.name]) state.schemaName = route.name;
    else if (route.page === 'schema') state.page = 'schemas';
  }
  function navigate(destination, push = true) {
    if (destination === 'quickstart' && state.page !== 'quickstart') state.currentStep = 0;
    const next = `#${destination}`;
    if (location.hash !== next) {
      if (push) history.pushState({ creditShieldDocs: true }, '', `${location.pathname}${location.search}${next}`);
      else history.replaceState({ creditShieldDocs: true }, '', `${location.pathname}${location.search}${next}`);
    }
    state.sidebarOpen = false;
    document.querySelector('.cs-docs-app')?.classList.remove('sidebar-open');
    readRoute();
    renderPageContent();
    window.scrollTo({ top: 0, behavior: 'instant' });
  }
  function updateNavigation() {
    const current = state.page === 'method' ? methodDestination(state.operationId) : state.page === 'schema' ? 'schemas' : state.page;
    document.querySelectorAll('.cs-sidebar-nav [data-go]').forEach((link) => {
      const active = link.dataset.go === current;
      link.classList.toggle('is-active', active);
      if (active) { link.setAttribute('aria-current', 'page'); const group = link.closest('[data-nav-group]'); if (group && !group.open) group.open = true; }
      else link.removeAttribute('aria-current');
    });
  }
  function renderCodeRail() {
    const rail = document.querySelector('[data-code-rail]');
    if (!rail) return;
    let operation = operations.find((op) => op.id === state.operationId) || operationByPath('/api/v1/bank/explain') || operations[0];
    let title = 'Пример интеграции';
    let request = requestExample(operation);
    let response = responseExample(operation, operation?.responses.find((r) => r.code.startsWith('2')));
    let responseSource = operation;
    let setupCode = null;
    let forcedStatus = null;
    if (state.page === 'quickstart') {
      const step = quickSteps()[state.currentStep] || quickSteps()[2];
      operation = step.operation || operation;
      responseSource = operation;
      title = step.title;
      if (step.kind === 'setup') { setupCode = step.code; request = null; response = null; }
      else if (step.kind === 'response') { request = null; response = step.response; }
      else { request = step.request; response = step.response; }
    } else if (state.page === 'method') {
      operation = operationById.get(state.operationId) || operation;
      title = operation?.summary || title;
      request = requestExample(operation);
      responseSource = operation;
      const selectedCode = state.responseCode[operation?.id] || operation?.responses.find((r) => r.code.startsWith('2'))?.code;
      const selected = operation?.responses.find((r) => r.code === selectedCode) || operation?.responses.find((r) => r.code.startsWith('2'));
      response = selected ? (responseExample(operation, selected) ?? {}) : null;
    } else if (state.page === 'intro') title = 'Первый запрос';
    else if (state.page === 'auth') title = 'Заголовок авторизации';
    else if (state.page === 'schemas') title = 'Пример структуры';
    else if (state.page === 'schema') title = SCHEMA_LABELS[state.schemaName] || state.schemaName;
    else if (state.page === 'openapi') { title = 'Фрагмент спецификации'; setupCode = JSON.stringify({ openapi: contract.openapi, info: contract.info, paths: Object.keys(contract.paths || {}) }, null, 2); }
    else if (state.page === 'limits') { title = 'Ограничения API'; request = null; response = null; }
    else if (state.page === 'errors') {
      const errorOperation = operations.find((op) => op.responses.some((item) => /^4\d\d$|^5\d\d$/.test(item.code)));
      const errorResponse = errorOperation?.responses.find((item) => /^4\d\d$|^5\d\d$/.test(item.code));
      if (errorOperation && errorResponse) {
        operation = errorOperation; responseSource = errorOperation; request = null; response = {}; forcedStatus = errorResponse.code;
      }
      title = 'Формат ответа об ошибке';
    }
    const methodLabel = operation ? `${operation.method} ${operation.path}` : '';
    state.rightCode = state.rightCode || {};
    if (setupCode !== null) state.rightCode.setup = setupCode;
    rail.innerHTML = `<div class="cs-code-rail-head"><div><span>ПРИМЕРЫ КОДА</span><h2>${esc(title)}</h2>${methodLabel ? `<code>${esc(methodLabel)}</code>` : ''}</div><button type="button" class="cs-code-rail-close" data-sidebar-close aria-label="Закрыть">×</button></div>
      ${setupCode !== null ? `<section class="cs-code-card"><div class="cs-code-card-head"><div><strong>Команда настройки</strong><small>${esc(state.currentStep < 2 ? 'Переменная окружения' : 'Спецификация')}</small></div><button type="button" data-copy-code="setup">Копировать</button></div>${codeWindow(setupCode, 'setup', 'Shell', true)}</section>` : ''}
      ${request !== null && request !== undefined ? renderCodeCard('request', operation, request, 'Запрос', null) : ''}
      ${response !== null && response !== undefined ? renderCodeCard('response', responseSource, response, 'Ответ', forcedStatus ? { status: forcedStatus } : null) : ''}
      ${request === null && response === null && setupCode === null ? `<div class="cs-code-placeholder"><strong>${esc(title)}</strong><p>Примеры доступны в соответствующем разделе документации.</p></div>` : ''}`;
  }
  function renderCodeCard(kind, operation, value, title, extra) {
    const isRequest = kind === 'request';
    let code = typeof value === 'string' ? value : pretty(value);
    const key = `${kind}`;
    const languages = isRequest && operation?.requestBody ? LANGUAGES.map((language) => `<button type="button" data-code-language="${language}" class="${state.language === language ? 'is-active' : ''}" aria-pressed="${state.language === language}">${language}</button>`).join('') : '';
    let selectedStatus = null;
    let statusTabs = '';
    if (!isRequest && operation) {
      const responses = operation.responses.filter((r) => /^2\d\d$/.test(r.code));
      const errors = operation.responses.filter((r) => /^4\d\d$|^5\d\d$/.test(r.code));
      const all = [...responses, ...errors];
      selectedStatus = extra?.status || state.responseCode[operation.id] || responses[0]?.code || all[0]?.code;
      statusTabs = all.map((r) => `<button type="button" data-code-status="${esc(r.code)}" class="${r.code === selectedStatus ? 'is-active' : ''}" aria-pressed="${r.code === selectedStatus}">${esc(r.code)}</button>`).join('');
      const selected = all.find((r) => r.code === selectedStatus);
      if (selected) {
        const example = responseExample(operation, selected);
        code = example !== null ? pretty(example) : `Пример ответа для HTTP ${selected.code} в OpenAPI не опубликован.\n\n${selected.description || ''}`;
      }
    } else if (isRequest && operation) {
      code = snippetsFor(operation, value, state.language);
    }
    const canCopy = !/^Пример ответа для HTTP/.test(code);
    const wrap = state.wrap[kind] !== false;
    state.rightCode = state.rightCode || {};
    state.rightCode[kind] = code;
    return `<section class="cs-code-card"><div class="cs-code-card-head"><div><strong>${title}</strong><small>${isRequest ? 'Пример запроса' : 'Ответ из OpenAPI'}</small></div><div class="cs-code-card-actions"><button type="button" data-copy-code="${key}" ${canCopy ? '' : 'disabled'} aria-label="Копировать код">Копировать</button><button type="button" data-expand-code="${key}" aria-label="Развернуть код">↗</button></div></div>${isRequest ? `<div class="cs-code-tabs" role="group" aria-label="Язык кода">${languages}</div>` : (statusTabs ? `<div class="cs-code-tabs" role="group" aria-label="HTTP статус">${statusTabs}</div>` : '')}<div class="cs-code-tools"><span>${isRequest ? esc(state.language) : (selectedStatus ? `HTTP ${esc(selectedStatus)}` : 'JSON')}</span><button type="button" data-wrap-code="${key}" aria-pressed="${wrap}">${wrap ? 'Перенос включён' : 'Без переноса'}</button></div>${codeWindow(code, key, isRequest ? state.language : 'JSON', !wrap)}</section>`;
  }
  function showSearchResults(query) {
    const box = document.querySelector('[data-search-results]');
    if (!box) return;
    const term = query.trim().toLocaleLowerCase('ru');
    if (!term) { box.hidden = true; box.innerHTML = ''; return; }
    const pages = [
      ['intro', 'Введение', 'Обзор возможностей API'], ['quickstart', 'Быстрый старт', 'Настройка подключения и первый запрос'],
      ['auth', 'Аутентификация', 'Ключ банковской интеграции'], ['schemas', 'Структуры данных', 'Поля и форматы'],
      ['errors', 'Коды ошибок', 'Ошибки, описанные в OpenAPI'], ['openapi', 'Спецификация OpenAPI', 'Скачать JSON']
    ];
    const results = [
      ...operations.filter((op) => `${op.method} ${op.path} ${op.summary} ${op.description}`.toLocaleLowerCase('ru').includes(term)).map((op) => ({ destination: methodDestination(op.id), title: `${op.method} ${op.summary}`, sub: op.path })),
      ...schemaEntries.filter(([name, schema]) => {
        const properties = Object.keys(resolveRef(schema).properties || {}).join(' ');
        return `${name} ${SCHEMA_LABELS[name] || ''} ${properties}`.toLocaleLowerCase('ru').includes(term);
      }).map(([name, schema]) => ({ destination: `schema/${encodeURIComponent(name)}`, title: SCHEMA_LABELS[name] || schema.title || name, sub: name })),
      ...errorResponses().filter((error) => `${error.code} ${error.description}`.toLocaleLowerCase('ru').includes(term)).map((error) => ({ destination: 'errors', title: `HTTP ${error.code}`, sub: error.description || 'Ответ об ошибке' })),
      ...pages.filter((item) => item.join(' ').toLocaleLowerCase('ru').includes(term)).map((item) => ({ destination: item[0], title: item[1], sub: item[2] }))
    ].slice(0, 12);
    box.innerHTML = results.length ? results.map((item, i) => `<button type="button" data-search-destination="${esc(item.destination)}" class="cs-search-result" data-search-index="${i}"><strong>${esc(item.title)}</strong><small>${esc(item.sub)}</small></button>`).join('') : '<p class="cs-search-empty">Ничего не найдено</p>';
    box.hidden = false;
  }
  let notifyTimer = null;
  function notify(message) {
    const live = document.querySelector('[data-live]');
    if (!live) return;
    if (notifyTimer) clearTimeout(notifyTimer);
    live.textContent = '';
    requestAnimationFrame(() => { live.textContent = message; });
    notifyTimer = setTimeout(() => { if (live.isConnected) live.textContent = ''; notifyTimer = null; }, 2200);
  }
  async function copyText(value, label = 'Код') {
    if (value == null || value === '') return;
    try {
      if (!navigator.clipboard || !window.isSecureContext) throw new Error('clipboard');
      await navigator.clipboard.writeText(value);
      notify('Скопировано');
    } catch {
      const dialog = document.querySelector('[data-copy-dialog]');
      const textarea = dialog?.querySelector('[data-copy-fallback]');
      if (textarea && dialog) { textarea.value = value; dialog.showModal(); textarea.focus(); textarea.select(); }
      notify('Текст выделен для копирования');
    }
  }
  function downloadOpenApi() {
    const blob = new Blob([JSON.stringify(contract, null, 2)], { type: 'application/vnd.oai.openapi+json' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = `creditshield-openapi-v${contract.info?.version || '1'}.json`;
    document.body.append(anchor); anchor.click(); anchor.remove(); setTimeout(() => URL.revokeObjectURL(url), 1500);
    notify('Спецификация OpenAPI скачана');
  }
  function openCodeDialog(key) {
    const code = state.rightCode?.[key];
    if (!code) return;
    const dialog = document.querySelector('[data-code-dialog]');
    const target = dialog?.querySelector('[data-dialog-code]');
    if (!dialog || !target) return;
    state.dialogCode = code;
    state.dialogTitle = key === 'response' ? 'Пример ответа' : 'Пример запроса';
    dialog.querySelector('[data-dialog-title]').textContent = state.dialogTitle;
    target.innerHTML = codeWindow(code, 'dialog', key === 'request' ? state.language : 'JSON', false);
    dialog.showModal();
  }
  function getCurrentOperation() { return operationById.get(state.operationId) || operations[0]; }
  function observeQuickSteps() {
    const steps = [...document.querySelectorAll('[data-quickstep]')];
    if (!steps.length || !('IntersectionObserver' in window)) return;
    const observer = new IntersectionObserver((entries) => {
      const visible = entries.filter((entry) => entry.isIntersecting).sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
      if (!visible) return;
      const next = Number(visible.target.dataset.quickstep);
      if (next !== state.currentStep) { state.currentStep = next; renderCodeRail(); }
    }, { rootMargin: '-18% 0px -60% 0px', threshold: [0.05, 0.25, 0.5] });
    steps.forEach((step) => observer.observe(step));
  }

  function mount(root, services) {
    const host = typeof root === 'string' ? document.querySelector(root) : root;
    if (!host || typeof host.replaceChildren !== 'function') throw new TypeError('CreditShield docs.mount: root must be a DOM element or selector.');
    const instanceId = `cs-docs-${++instanceNumber}`;
    host.classList.add('cs-page--docs');
    host.dataset.docsMounted = 'true';
    host.replaceChildren();
    host.insertAdjacentHTML('beforeend', shellMarkup(instanceId));
    readRoute();
    const app = host.querySelector('.cs-docs-app');
    let searchSelection = -1;
    let unmounted = false;

    function updateView() {
      renderPageContent();
      if (state.sidebarOpen) app.classList.add('sidebar-open'); else app.classList.remove('sidebar-open');
    }
    function handleClick(event) {
      const go = event.target.closest('[data-go]');
      if (go) { event.preventDefault(); navigate(go.dataset.go); return; }
      if (event.target.closest('[data-sidebar-toggle]')) { state.sidebarOpen = !state.sidebarOpen; app.classList.toggle('sidebar-open', state.sidebarOpen); return; }
      if (event.target.closest('[data-sidebar-close]')) { state.sidebarOpen = false; app.classList.remove('sidebar-open'); return; }
      if (event.target.closest('[data-download-openapi]')) { downloadOpenApi(); return; }
      const searchDestination = event.target.closest('[data-search-destination]');
      if (searchDestination) { document.querySelector('[data-search-results]').hidden = true; document.querySelector('[data-search-input]')?.blur(); navigate(searchDestination.dataset.searchDestination); return; }
      const copyRaw = event.target.closest('[data-copy-raw]');
      if (copyRaw) { copyText(copyRaw.dataset.copyRaw); return; }
      const codeCopy = event.target.closest('[data-copy-code]');
      if (codeCopy) {
        const key = codeCopy.dataset.copyCode;
        copyText(state.rightCode?.[key] || (key === 'setup' ? document.querySelector('[data-code-window="setup"] pre code')?.innerText : ''));
        codeCopy.textContent = 'Скопировано'; setTimeout(() => { if (codeCopy.isConnected) codeCopy.textContent = 'Копировать'; }, 1400);
        return;
      }
      const wrap = event.target.closest('[data-wrap-code]');
      if (wrap) { const key = wrap.dataset.wrapCode; state.wrap[key] = !(state.wrap[key] !== false); renderCodeRail(); return; }
      const expand = event.target.closest('[data-expand-code]');
      if (expand) { openCodeDialog(expand.dataset.expandCode); return; }
      const lang = event.target.closest('[data-code-language]');
      if (lang) { state.language = lang.dataset.codeLanguage; renderCodeRail(); return; }
      const status = event.target.closest('[data-code-status]');
      if (status) { const op = getCurrentOperation(); if (op) state.responseCode[op.id] = status.dataset.codeStatus; renderCodeRail(); return; }
      const step = event.target.closest('[data-next-step]');
      if (step) { const index = Number(step.dataset.nextStep); document.querySelector(`#quickstep-${index + 1}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' }); return; }
      if (event.target.closest('[data-toggle-source]')) { const d = document.querySelector('[data-openapi-source]'); d.open = !d.open; return; }
      if (event.target.closest('[data-dialog-close]')) { document.querySelector('[data-code-dialog]')?.close(); return; }
      if (event.target.closest('[data-dialog-copy]')) { copyText(state.dialogCode, 'Код'); return; }
    }
    function handleInput(event) {
      if (event.target.matches('[data-search-input]')) { showSearchResults(event.target.value); searchSelection = -1; }
    }
    function handleKey(event) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault(); const search = document.querySelector('[data-search-input]'); search?.focus(); search?.select();
      }
      if (event.key === 'Escape') {
        document.querySelector('[data-search-results]').hidden = true;
        state.sidebarOpen = false; app.classList.remove('sidebar-open');
        document.querySelector('[data-code-dialog]')?.close();
      }
      if (event.target.matches('[data-search-input]')) {
        const results = [...document.querySelectorAll('[data-search-destination]')];
        if (event.key === 'ArrowDown' && results.length) { event.preventDefault(); searchSelection = (searchSelection + 1) % results.length; results[searchSelection].focus(); }
        if (event.key === 'Enter' && results.length) { event.preventDefault(); const choice = results[searchSelection >= 0 ? searchSelection : 0]; navigate(choice.dataset.searchDestination); document.querySelector('[data-search-results]').hidden = true; }
      }
    }
    function handlePopState() { readRoute(); state.sidebarOpen = false; updateView(); }
    app.addEventListener('click', handleClick);
    app.addEventListener('input', handleInput);
    app.addEventListener('keydown', handleKey);
    app.addEventListener('toggle', (event) => { const group = event.target.closest('[data-nav-group]'); if (group) state.groupOpen[group.dataset.navGroup] = group.open; }, true);
    window.addEventListener('popstate', handlePopState);
    window.addEventListener('hashchange', handlePopState);
    const initialHash = `${location.pathname}${location.search}#${state.page}`;
    if (!location.hash) history.replaceState({ creditShieldDocs: true }, '', initialHash);
    updateView();

    // Keep the API reference synchronized with the published OpenAPI endpoint.
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 4500);
    fetch('/api/v1/openapi.json', { headers: { Accept: 'application/json' }, cache: 'no-store', credentials: 'omit', signal: controller.signal })
      .then((response) => { if (!response.ok) throw new Error(`OpenAPI HTTP ${response.status}`); return response.json(); })
      .then((spec) => {
        if (unmounted || !spec || !spec.paths || !spec.info) return;
        refreshContract(spec);
        const nav = app.querySelector('[data-sidebar-nav]');
        if (nav) nav.innerHTML = sidebarMarkup();
        updateView();
      })
      .catch(() => { /* The embedded OpenAPI snapshot remains available if the service cannot be reached. */ })
      .finally(() => clearTimeout(timeout));

    return function unmount() {
      unmounted = true; controller.abort(); clearTimeout(timeout);
      app.removeEventListener('click', handleClick);
      app.removeEventListener('input', handleInput);
      app.removeEventListener('keydown', handleKey);
      window.removeEventListener('popstate', handlePopState);
      window.removeEventListener('hashchange', handlePopState);
      host.replaceChildren(); delete host.dataset.docsMounted;
    };
  }

  window.CreditShieldPages = window.CreditShieldPages || {};
  window.CreditShieldPages.docs = { mount };
  function autoMount() {
    document.querySelectorAll('[data-docs-root]').forEach((root) => {
      if (!root.dataset.docsMounted) { mount(root, window.CreditShieldServices || {}); root.dataset.docsMounted = 'true'; }
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', autoMount, { once: true });
  else autoMount();
})(window, document);
