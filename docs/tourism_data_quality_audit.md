# 2025 tourism data quality audit

The Sri Lanka Tourism Development Authority (SLTDA) extraction successfully
published all **12 monthly partitions** under `data/processed/tourism_v2/year=2025/`.
The audit verified **1,032 detailed records**, **zero duplicate records**,
**24 logged warnings**, and **zero critical errors**. February and December
passed without warnings. The other ten months published with `WARNING` status.

## Partition and national reconciliation

Every partition contains `country_arrivals.csv`, `monthly_summary.csv`, and
`data_quality_report.json`. The duplicate check used the month and market as
the key for named markets. For `Others`, it also used the SLTDA region and
subregion so each geographical bucket was checked separately.

Air plus sea equaled total arrivals on all 1,032 rows. The detail sums matched
the national monthly totals and the independent PDF summary for both years.
The annual sums matched the December PDF's annual summary (page 4) and the
national YTD row (page 20). The 2024 figures are the prior-year counts reported
in the 2025 PDFs.

| Month | Detail records | 2025 arrivals | 2024 arrivals | Warnings |
| --- | ---: | ---: | ---: | ---: |
| Jan | 86 | 252,761 | 208,253 | 1 |
| Feb | 86 | 240,217 | 218,350 | 0 |
| Mar | 86 | 229,298 | 209,181 | 1 |
| Apr | 86 | 174,608 | 148,867 | 1 |
| May | 86 | 132,919 | 112,128 | 4 |
| Jun | 86 | 138,241 | 113,470 | 5 |
| Jul | 86 | 200,244 | 187,810 | 1 |
| Aug | 86 | 198,235 | 164,609 | 1 |
| Sep | 86 | 158,971 | 122,140 | 5 |
| Oct | 86 | 165,193 | 135,907 | 4 |
| Nov | 86 | 212,906 | 184,158 | 1 |
| Dec | 86 | 258,928 | 248,592 | 0 |
| **Total** | **1,032** | **2,362,521** | **2,053,465** | **24** |

## Logged warnings

The audit checked the flagged values and headings against the original PDFs.
Each warning reflects a source omission, inconsistent printed figure, or
incorrect running header. These findings support the non-critical severity.
The page references use one-based PDF page numbers. Differences are published
minus calculated. `pp` means percentage points. A printed dash has no numeric
difference.

| Month | Validation rule | Published | Calculated or expected | Difference | PDF page | Reason | Downstream effect |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| Jan | `missing_percentage` | Dash | +1,300.00% | N/A | 15 | Nigeria YoY rate omitted. | Published YoY field is blank. |
| Mar | `published_percentage` | −24.50% | −24.16% | −0.34 pp | 17 | Czech Republic YoY rate disagrees with monthly counts. | Affects calculations that reuse the published rate. |
| Apr | `running_header_period` | March 2025 | April 2025 | One month early | 10 | The running header says March. The summary and detail-table headings identify April. | None. The partition is April. |
| May | `region_air_plus_sea` | 40,108 | 40,107 | +1 | 15 | Europe's printed total exceeds 37,991 air plus 2,116 sea. | Published PDF subtotal only. |
| May | `region_subtotal` | 37,991 | 37,992 | −1 | 15 | Europe's printed air subtotal is below the sum of the detail rows. | Published PDF subtotal only. |
| May | `national_detail_other` | 896,799 | 896,779 | +20 | 16 | The national prior-year YTD exceeds the sum of market-level prior-year YTD counts. | Affects use of May's published prior-year YTD. |
| May | `national_ytd_from_months` | 896,799 | 896,779 | +20 | 16 | The same national prior-year YTD exceeds the sum of January through May prior-year monthly counts. | Affects use of May's published prior-year YTD. |
| Jun | `published_percentage` | −71.20% | −3.03% | −68.17 pp | 17 | Costa Rica YTD rate disagrees with YTD counts of 64 and 66. | Affects calculations that reuse the published rate. |
| Jun | `published_percentage` | +20.80% | −64.15% | +84.95 pp | 17 | Jamaica YTD rate disagrees with YTD counts of 19 and 53. | Affects calculations that reuse the published rate. |
| Jun | `missing_percentage` | Dash | +962.07% | N/A | 17 | Kenya YoY rate omitted. | Published YoY field is blank. |
| Jun | `missing_percentage` | Dash | +1,100.00% | N/A | 17 | Nigeria YoY rate omitted. | Published YoY field is blank. |
| Jun | `subregion_subtotal` | 12,890 | 12,809 | +81 | 18 | Northern Europe prior-year subtotal exceeds the sum of the detail rows. | Published PDF subtotal only. |
| Jul | `published_percentage` | +13.70% | +13.83% | −0.13 pp | 17 | Europe YoY rate disagrees with subtotal counts of 103,349 and 90,793. | Published PDF subtotal rate only. |
| Aug | `missing_percentage` | Dash | +3,200.00% | N/A | 18 | North East Asia `Others` YoY rate omitted. | Published YoY field is blank. |
| Sep | `subregion_subtotal` | 62 | 58 | +4 | 17 | Caribbean & Central America prior-year subtotal exceeds the sum of 2, 12, and 44 from the detail rows. | Published PDF subtotal only. |
| Sep | `missing_percentage` | Dash | +403.03% | N/A | 18 | Myanmar YoY rate omitted. | Published YoY field is blank. |
| Sep | `missing_percentage` | Dash | +600.00% | N/A | 18 | South East Asia `Others` YoY rate omitted. | Published YoY field is blank. |
| Sep | `missing_percentage` | Dash | +272.84% | N/A | 19 | Iraq YoY rate omitted. | Published YoY field is blank. |
| Sep | `missing_percentage` | Dash | +581.82% | N/A | 19 | Middle East `Others` YoY rate omitted. | Published YoY field is blank. |
| Oct | `subregion_air_plus_sea` | 287 | 402 | −115 | 18 | South America total is below its printed air plus sea of 402 plus zero. | Published PDF subtotal only. |
| Oct | `subregion_subtotal` | 287 | 402 | −115 | 18 | The same South America total is below the sum of the detail rows. | Published PDF subtotal only. |
| Oct | `missing_percentage` | Dash | +457.14% | N/A | 18 | Nigeria YoY rate omitted. | Published YoY field is blank. |
| Oct | `missing_percentage` | Dash | +850.00% | N/A | 19 | North East Asia `Others` YoY rate omitted. | Published YoY field is blank. |
| Nov | `missing_percentage` | Dash | +484.62% | N/A | 19 | Myanmar YoY rate omitted. | Published YoY field is blank. |

## Additional market-level annual YTD discrepancies

Eight December YTD fields differed from the sums of the corresponding monthly
detail counts. These differences are visible in the source figures and are
outside the 24 logged warnings. The differences offset within each year, so
the national totals reconcile even though the market-level figures differ.

| Year | Market | Published December YTD | Sum of monthly detail | Difference | December PDF page |
| --- | --- | ---: | ---: | ---: | ---: |
| 2025 | Costa Rica | 111 | 109 | +2 | 18 |
| 2025 | Jamaica | 53 | 55 | −2 | 18 |
| 2025 | Sub-Saharan Africa `Others` | 5,731 | 5,729 | +2 | 18 |
| 2025 | Oceania `Others` | 468 | 470 | −2 | 19 |
| 2024 | Costa Rica | 95 | 91 | +4 | 18 |
| 2024 | Jamaica | 98 | 102 | −4 | 18 |
| 2024 | South America `Others` | 728 | 717 | +11 | 18 |
| 2024 | Oceania `Others` | 379 | 390 | −11 | 19 |

## Analytics decision

Keep the original extracted values as the record of what SLTDA published.
Published rates, YTD fields, and missing values remain available for traceability.
January's YTD fields are derived from the January monthly figures because the
report supplies monthly columns only. For downstream analytics, use validated
monthly detail from partitions marked `PASS` or `WARNING` and calculate metrics
as follows.

- **Annual arrivals** sum the twelve monthly counts for the year.
- **Regional and subregional arrivals** sum the corresponding detail under the
  published SLTDA geography. Include each `Others` bucket once.
- **YTD arrivals** sum January through the selected month. Match the same period
  for the prior year.
- **YoY and YTD growth** use `(current count − prior-year count) / prior-year count`
  for the corresponding geography and period. Express the result as a percentage
  and leave it undefined when the prior-year denominator is zero.

The national reconciliation verifies the total across all markets. It cannot
establish that individual market YTD values reconcile, as the offsetting
December differences show.

## Windows output directory

The original `data/processed/tourism` directory had a Windows filesystem
permission problem. Attempts to rename it returned `[WinError 5] Access is denied`,
and its monthly subdirectories were inaccessible from normal PowerShell. The
extractor defaults to `data/processed/tourism_v2`, which preserves the
`year=YYYY/month=MM/` structure. The default root is shared through
`src.ingestion.tourism_paths`, and `--output-dir` accepts an alternate root.
The audit covers only the outputs under `tourism_v2`.
