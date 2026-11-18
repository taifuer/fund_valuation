import { MILLION, defineCompany } from './shared';

export default defineCompany({
  "id": "siemens",
  "name": "西门子",
  "nameEn": "Siemens",
  "ticker": "SIE.DE",
  "region": "europe",
  "regionLabel": "欧洲",
  "currency": "EUR",
  "sourceName": "Siemens Financial Results",
  "sourceUrl": "https://www.siemens.com/en-us/company/investor-relations/annual-reports/",
  "latestReport": {
    "period": "FY2026",
    "publishedAt": "2026-11-12",
    "sourceLabel": "西门子 FY2026 初步全年业绩",
    "sourceUrl": "https://assets.new.siemens.com/siemens/assets/api/uuid:11b1a70b-f540-45bb-824f-0b3fbb927e1b/HQCOPR202611097494EN.pdf"
  },
  "reportReferences": [{
    "period": "FY2026 Q1",
    "publishedAt": "2026-02-12",
    "sourceLabel": "西门子 FY2026 Q1 季度业绩",
    "sourceUrl": "https://assets.new.siemens.com/siemens/assets/api/uuid:958b35dc-9844-4e7f-b30e-eb795d9e74da/HQPR202602097341EN.pdf"
  }, {
    "period": "FY2026 Q2",
    "publishedAt": "2026-05-13",
    "sourceLabel": "西门子 FY2026 Q2 季度业绩",
    "sourceUrl": "https://assets.new.siemens.com/siemens/assets/api/uuid:d4072f41-f21d-4287-af75-0cb72c194262/HQCOPR202605117394EN.pdf"
  }, {
    "period": "FY2026 Q3",
    "publishedAt": "2026-08-06",
    "sourceLabel": "西门子 FY2026 Q3 季度业绩",
    "sourceUrl": "https://assets.new.siemens.com/siemens/assets/api/uuid:bdf8b45d-34dc-4911-ad72-5aa2a03d1d40/HQCOPR202608037433EN.pdf"
  }, {
    "period": "FY2026 Q4",
    "publishedAt": "2026-11-12",
    "sourceLabel": "西门子 FY2026 第四季度业绩",
    "sourceUrl": "https://assets.new.siemens.com/siemens/assets/api/uuid:11b1a70b-f540-45bb-824f-0b3fbb927e1b/HQCOPR202611097494EN.pdf"
  }],
  "methodologyNote": "营业利润采用公司披露的 Industrial Business Profit（FY2020 及以前为 Adjusted EBITA）；研发费用采用合并损益表；FY2020 能源业务拆分造成收入与员工口径显著变化。",
  "employeeScope": "期末集团员工；季报按千人披露，微小变动不宜视为精确增减",
  "employeeMarkers": [
    {
      "period": "FY2020",
      "label": "能源拆分",
      "note": "FY2020 Siemens Energy 被列为终止经营并完成拆分，员工与业务范围前后不完全可比。"
    }
  ],
  "metricMarkers": [
    {
      "metric": "revenue",
      "period": "FY2020",
      "label": "能源拆分",
      "note": "FY2020 Siemens Energy 被列为终止经营并完成拆分，收入范围前后不完全可比。"
    },
    {
      "metric": "operatingProfit",
      "period": "FY2021",
      "label": "名称调整",
      "note": "FY2021 起公司将核心经营指标名称由 Adjusted EBITA 调整为 Industrial Business Profit。"
    }
  ],
  "moneyScale": MILLION,
  "researchAndDevelopment": {
    "annual": {
      "FY2018": 5600,
      "FY2019": 5700,
      "FY2020": 4601,
      "FY2021": 4900,
      "FY2022": 5600,
      "FY2023": 6200,
      "FY2024": 6276,
      "FY2025": 6559,
      "FY2026": 6909
    },
    "quarterly": {
      "FY2025 Q1": 1545,
      "FY2025 Q2": 1621,
      "FY2025 Q3": 1650,
      "FY2025 Q4": 1744,
      "FY2026 Q1": 1637,
      "FY2026 Q2": 1654,
      "FY2026 Q3": 1703,
      "FY2026 Q4": 1915
    }
  },
  "annual": [
    [
      "FY2018",
      "2018-09-30",
      83049,
      8800,
      379000
    ],
    [
      "FY2019",
      "2019-09-30",
      86849,
      9000,
      385000
    ],
    [
      "FY2020",
      "2020-09-30",
      57139,
      7600,
      293000
    ],
    [
      "FY2021",
      "2021-09-30",
      62265,
      8786,
      303000
    ],
    [
      "FY2022",
      "2022-09-30",
      71977,
      10277,
      311000
    ],
    [
      "FY2023",
      "2023-09-30",
      77800,
      11430,
      320000
    ],
    [
      "FY2024",
      "2024-09-30",
      75930,
      11390,
      327000
    ],
    [
      "FY2025",
      "2025-09-30",
      78914,
      11766,
      317562
    ],
    [
      "FY2026",
      "2026-09-30",
      83372,
      13292,
      319000
    ]
  ],
  "quarterly": [
    [
      "FY2021 Q1",
      "2020-12-31",
      14100,
      2100
    ],
    [
      "FY2021 Q2",
      "2021-03-31",
      14700,
      2100
    ],
    [
      "FY2021 Q3",
      "2021-06-30",
      16100,
      2300
    ],
    [
      "FY2021 Q4",
      "2021-09-30",
      17365,
      2286
    ],
    [
      "FY2022 Q1",
      "2021-12-31",
      16500,
      2500
    ],
    [
      "FY2022 Q2",
      "2022-03-31",
      17000,
      1800
    ],
    [
      "FY2022 Q3",
      "2022-06-30",
      17900,
      2900
    ],
    [
      "FY2022 Q4",
      "2022-09-30",
      20577,
      3077
    ],
    [
      "FY2023 Q1",
      "2022-12-31",
      18100,
      2700
    ],
    [
      "FY2023 Q2",
      "2023-03-31",
      19400,
      2600
    ],
    [
      "FY2023 Q3",
      "2023-06-30",
      18900,
      2800
    ],
    [
      "FY2023 Q4",
      "2023-09-30",
      21400,
      3330
    ],
    [
      "FY2024 Q1",
      "2023-12-31",
      17700,
      2700
    ],
    [
      "FY2024 Q2",
      "2024-03-31",
      18500,
      2500
    ],
    [
      "FY2024 Q3",
      "2024-06-30",
      18900,
      3000
    ],
    [
      "FY2024 Q4",
      "2024-09-30",
      20830,
      3190
    ],
    [
      "FY2025 Q1",
      "2024-12-31",
      18353,
      2517
    ],
    [
      "FY2025 Q2",
      "2025-03-31",
      19757,
      3239
    ],
    [
      "FY2025 Q3",
      "2025-06-30",
      19377,
      2820
    ],
    [
      "FY2025 Q4",
      "2025-09-30",
      21427,
      3190,
      318000
    ],
    [
      "FY2026 Q1",
      "2025-12-31",
      19139,
      2904,
      317000
    ],
    [
      "FY2026 Q2",
      "2026-03-31",
      19756,
      2969,
      317000
    ],
    [
      "FY2026 Q3",
      "2026-06-30",
      20794,
      3524,
      317000
    ],
    [
      "FY2026 Q4",
      "2026-09-30",
      23683,
      3895,
      319000
    ]
  ]
});
