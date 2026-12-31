#!/usr/bin/env python3
"""Offline tests for price breaks: which sessions are marked, and what never crosses one.

Intent, as requested: Yahoo leaves some demergers and bonuses unadjusted, so the engine flags
such price jumps and does not signal across them. Where an NSE bonus or split ratio accounts for
a jump, the earlier bars are restated by it instead of cut. A demerger or scheme is restated by
the ex-date opening price and labelled an estimate that includes that day's market move, one
that moves the price 5% or less too. NSE's other corporate actions are listed and adjusted or
flagged, and with NSE unreachable the last saved list is used and dated. Yahoo can apply a ratio
days before the NSE ex-date, so a ratio-sized jump in the weeks before an announced ex-date is
restated or flagged too, however small the move.
"""
import contextlib
import json
import math
import os
import sys
import tempfile
import types
from datetime import date, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from finance import paths, spine
from finance.compute import backtest, basket, rotation, spec_inputs, strategy, ta, technicals, trade_check
from finance.sources import filings, prices
from finance.tests.harness import approx, check, run

pd = ta.pd

# Yahoo daily bars as downloaded on 2026-12-30, before dividend adjustment:
# (date, open, high, low, close, adjusted close, volume).
YAHOO = {
    # Bonus 1:2, ex 4 Jun 2026, applied from 1 Jan 2026.
    "TRENT": [
        ('2025-12-08', 4183.1, 4202.0, 4075.1, 4090.5, 4084.464355, 1028704),
        ('2025-12-09', 4049.6, 4118.1, 3988.0, 4085.4, 4079.371826, 1671211),
        ('2025-12-10', 4080.0, 4138.0, 4010.1, 4018.3, 4012.371094, 737740),
        ('2025-12-11', 4022.0, 4060.6, 3930.1, 4047.5, 4041.527832, 1815905),
        ('2025-12-12', 4077.9, 4092.8, 4049.9, 4075.4, 4069.386719, 534723),
        ('2025-12-15', 4067.0, 4129.2, 4012.5, 4109.0, 4102.937012, 459769),
        ('2025-12-16', 4115.0, 4143.7, 4085.5, 4108.7, 4102.637695, 562479),
        ('2025-12-17', 4100.1, 4119.9, 4036.0, 4045.2, 4039.231201, 460320),
        ('2025-12-18', 4050.0, 4056.8, 3993.7, 4030.0, 4024.053711, 614346),
        ('2025-12-19', 4034.0, 4072.0, 4025.0, 4062.2, 4056.206055, 501005),
        ('2025-12-22', 4080.0, 4225.0, 4063.9, 4206.8, 4200.592773, 1316448),
        ('2025-12-23', 4234.0, 4236.1, 4176.6, 4189.4, 4183.218262, 662345),
        ('2025-12-24', 4209.0, 4313.3, 4183.1, 4289.6, 4283.270508, 960632),
        ('2025-12-26', 4290.0, 4338.4, 4263.0, 4285.3, 4278.976562, 1029780),
        ('2025-12-29', 4303.2, 4319.9, 4211.1, 4226.0, 4219.764648, 423139),
        ('2025-12-30', 4226.0, 4257.7, 4187.8, 4207.7, 4201.491699, 670540),
        ('2025-12-31', 4225.0, 4288.1, 4212.0, 4279.0, 4272.686523, 426359),
        ('2026-01-01', 2852.67, 2872.0, 2837.2, 2864.93, 2860.706055, 561898),
        ('2026-01-02', 2866.67, 2958.6, 2859.73, 2939.73, 2935.395752, 1343563),
        ('2026-01-05', 2939.73, 2971.33, 2904.67, 2953.2, 2948.842529, 764686),
        ('2026-01-06', 2805.53, 2805.53, 2662.67, 2698.4, 2694.418457, 9216280),
        ('2026-01-07', 2700.0, 2714.33, 2658.8, 2707.0, 2703.005859, 2216505),
        ('2026-01-08', 2719.2, 2729.67, 2653.33, 2660.27, 2656.341309, 1294783),
        ('2026-01-09', 2653.33, 2672.67, 2634.0, 2648.6, 2644.692139, 1153431),
        ('2026-01-12', 2660.0, 2710.67, 2639.27, 2704.27, 2700.276367, 1362049),
        ('2026-01-13', 2705.33, 2706.67, 2551.87, 2614.6, 2610.742188, 2478213),
        ('2026-01-14', 2604.0, 2633.33, 2590.8, 2621.47, 2617.598633, 1082931),
        ('2026-01-15', 2621.47, 2621.47, 2621.47, 2621.47, 2617.598633, 0),
        ('2026-01-16', 2606.67, 2651.87, 2593.33, 2599.8, 2595.964111, 1300899),
        ('2026-01-19', 2599.73, 2637.27, 2587.33, 2630.4, 2626.518799, 933921),
        ('2026-01-20', 2642.0, 2642.6, 2546.2, 2557.4, 2553.626465, 1369123),
        ('2026-01-21', 2557.33, 2564.07, 2462.07, 2509.6, 2505.897217, 2146752),
        ('2026-01-22', 2516.4, 2565.93, 2511.73, 2535.87, 2532.125, 1749508),
        ('2026-01-23', 2560.0, 2560.0, 2496.0, 2503.93, 2500.23877, 711565),
        ('2026-01-27', 2517.73, 2545.33, 2478.73, 2530.07, 2526.333496, 1495369),
        ('2026-01-28', 2538.67, 2583.0, 2534.07, 2576.0, 2572.198975, 969787),
        ('2026-01-29', 2566.67, 2571.8, 2505.33, 2549.2, 2545.438477, 1154493),
        ('2026-01-30', 2543.33, 2561.2, 2500.73, 2523.67, 2519.943115, 1605357),
    ],
    # Bonus 1:4, ex 4 Jul 2025, applied from 1 Jan 2025: a gap under 25%.
    "CONCOR": [
        ('2024-12-27', 781.0, 787.8, 778.0, 784.15, 759.269653, 729821),
        ('2024-12-30', 785.1, 789.5, 771.6, 779.3, 754.573364, 1350115),
        ('2024-12-31', 779.3, 792.35, 773.0, 788.0, 762.997375, 559314),
        ('2025-01-01', 629.6, 632.32, 620.4, 623.44, 603.658752, 553843),
        ('2025-01-02', 627.2, 632.0, 620.52, 631.76, 611.714783, 450577),
        ('2025-01-03', 631.76, 636.32, 626.4, 628.64, 608.693726, 900001),
    ],
    # Demerger, ex 19 Oct 2022.
    "AARTIIND": [
        ('2022-10-14', 787.0, 792.0, 778.8, 780.5, 771.790833, 604976),
        ('2022-10-17', 778.0, 807.9, 770.0, 788.05, 779.256592, 1918905),
        ('2022-10-18', 792.0, 795.6, 738.0, 744.9, 736.588135, 2022998),
        ('2022-10-19', 650.1, 710.0, 642.3, 683.35, 675.724915, 4050217),
        ('2022-10-20', 684.0, 700.0, 681.25, 686.6, 678.938599, 1583964),
        ('2022-10-21', 692.6, 696.85, 675.0, 677.9, 670.335754, 638757),
    ],
    # A real 22% opening gap.
    "IRFC": [
        ('2024-01-12', 109.0, 114.0, 108.85, 113.4, 107.911362, 199380642),
        ('2024-01-15', 113.4, 113.4, 113.4, 113.4, 107.911362, 0),
        ('2024-01-16', 138.6, 146.8, 136.15, 141.85, 134.98436, 492705331),
        ('2024-01-17', 138.0, 150.7, 133.05, 149.1, 141.883469, 336463589),
        ('2024-01-18', 153.0, 155.0, 136.3, 146.25, 139.171417, 272134347),
    ],
    # A halved price with no NSE action for it.
    "CDSL": [
        ('2017-06-30', 250.0, 269.95, 250.0, 261.75, 236.262619, 49138291),
        ('2017-07-03', 131.0, 132.35, 121.57, 131.07, 118.311836, 28891226),
        ('2017-07-04', 131.75, 135.45, 131.5, 132.65, 119.733459, 8969060),
        ('2017-07-05', 132.95, 133.25, 131.07, 131.98, 119.124214, 3755496),
        ('2017-07-06', 132.2, 149.2, 131.2, 146.95, 132.641037, 34800662),
    ],
    # Demerger, ex 14 Oct 2025.
    "TMPV": [
        ('2025-09-19', 713.5, 713.5, 704.95, 707.45, 701.629761, 12127319),
        ('2025-09-22', 709.0, 712.0, 694.85, 696.25, 690.521912, 9688597),
        ('2025-09-23', 701.8, 707.8, 697.0, 701.35, 695.579956, 11904667),
        ('2025-09-24', 700.5, 703.3, 681.3, 682.95, 677.33136, 13252215),
        ('2025-09-25', 669.9, 675.0, 655.3, 664.3, 658.834778, 24687611),
        ('2025-09-26', 666.0, 680.35, 662.35, 672.9, 667.364014, 15780434),
        ('2025-09-29', 684.0, 685.0, 670.0, 672.5, 666.967285, 13014474),
        ('2025-09-30', 672.0, 683.5, 666.65, 680.2, 674.603943, 15001606),
        ('2025-10-01', 681.0, 720.0, 679.2, 718.35, 712.440063, 30163206),
        ('2025-10-03', 718.5, 739.7, 715.0, 716.1, 710.208557, 27786917),
        ('2025-10-06', 718.0, 718.5, 703.95, 712.65, 706.786987, 10333314),
        ('2025-10-07', 712.65, 712.9, 697.15, 698.05, 692.307068, 13099357),
        ('2025-10-08', 694.9, 702.0, 679.0, 681.55, 675.942871, 16568975),
        ('2025-10-09', 684.6, 685.0, 668.8, 681.1, 675.496521, 16202851),
        ('2025-10-10', 684.8, 688.6, 666.9, 678.95, 673.364258, 16069904),
        ('2025-10-13', 679.0, 679.4, 658.1, 660.75, 655.313965, 33288645),
        ('2025-10-14', 400.0, 421.55, 376.3, 395.45, 392.196625, 52267874),
        ('2025-10-15', 403.0, 403.0, 388.0, 390.85, 387.63446, 26953559),
        ('2025-10-16', 395.45, 400.45, 389.55, 396.8, 393.535492, 21983752),
        ('2025-10-17', 396.8, 402.5, 392.25, 396.6, 393.337158, 16564547),
        ('2025-10-20', 400.05, 403.4, 396.6, 399.75, 396.461243, 10471672),
        ('2025-10-21', 402.8, 403.4, 400.05, 401.85, 398.543976, 3449156),
        ('2025-10-23', 407.5, 408.9, 403.6, 405.85, 402.511047, 14126009),
        ('2025-10-24', 406.95, 408.5, 401.0, 403.3, 399.982025, 6311744),
        ('2025-10-27', 404.0, 411.4, 403.65, 410.05, 406.676483, 10699376),
        ('2025-10-28', 411.3, 414.15, 408.55, 411.5, 408.114563, 10332279),
        ('2025-10-29', 412.5, 415.0, 407.05, 411.35, 407.96582, 8485023),
        ('2025-10-30', 412.7, 419.0, 408.1, 412.45, 409.056763, 8783965),
        ('2025-10-31', 414.05, 417.5, 409.05, 410.0, 406.626923, 8012169),
        ('2025-11-03', 414.0, 417.85, 410.1, 417.0, 413.569305, 8952229),
        ('2025-11-04', 417.4, 417.5, 405.1, 406.5, 403.155701, 8889004),
        ('2025-11-06', 407.15, 409.7, 405.4, 407.85, 404.494598, 6862359),
        ('2025-11-07', 406.7, 407.2, 401.45, 405.7, 402.362305, 6930046),
        ('2025-11-10', 406.0, 412.95, 406.0, 410.45, 407.073212, 7913640),
        ('2025-11-11', 412.55, 413.7, 402.65, 407.6, 404.246674, 8120946),
        ('2025-11-12', 407.6, 411.4, 401.9, 402.15, 398.841492, 12940220),
    ],
    # Bonus 1:1 and a split from Rs 2 to Re 1, both ex 5 Mar 2024, applied from 1 Jan 2024.
    "CGCL": [
        ('2023-12-27', 768.05, 794.5, 765.05, 777.2, 775.255859, 161060),
        ('2023-12-28', 773.1, 780.0, 767.75, 771.55, 769.619995, 50213),
        ('2023-12-29', 766.5, 775.8, 765.1, 769.65, 767.724792, 39669),
        ('2024-01-01', 191.2, 196.25, 191.2, 193.73, 193.240402, 159768),
        ('2024-01-02', 194.7, 195.29, 192.07, 192.93, 192.442398, 196008),
        ('2024-01-03', 192.93, 195.1, 192.32, 193.86, 193.377563, 140060),
        ('2024-01-04', 193.86, 193.86, 191.39, 193.18, 192.691788, 141192),
    ],
    # Split from Rs 10 to Rs 5, ex 7 Dec 2017: Yahoo left 6 Dec alone on the old share basis.
    "NBIFIN": [
        ('2017-12-04', 1284.0, 1284.0, 1235.5, 1264.32, 1263.010254, 526),
        ('2017-12-05', 1263.5, 1277.0, 1253.0, 1276.5, 1275.172607, 90),
        ('2017-12-06', 2507.05, 2625.0, 2507.05, 2602.65, 2599.943604, 356),
        ('2017-12-07', 1347.9, 1561.0, 1305.0, 1471.7, 1470.169556, 1061),
        ('2017-12-08', 1488.35, 1520.0, 1378.0, 1482.55, 1481.008423, 407),
        ('2017-12-11', 1594.0, 1594.0, 1345.6, 1424.0, 1422.519287, 312),
        ('2017-12-12', 1484.8, 1484.8, 1311.0, 1318.1, 1316.729492, 340),
    ],
    # Bonus 2:1, ex 24 Dec 2026, applied from 15 Dec: nine days early.
    "SBCL": [
        ('2026-11-02', 1042.900024, 1088.800049, 997.400024, 1029.0, 1028.338257, 401624),
        ('2026-11-03', 1039.900024, 1065.0, 1035.300049, 1056.800049, 1056.120483, 170554),
        ('2026-11-04', 1070.5, 1144.0, 981.5, 1071.300049, 1070.611084, 825689),
        ('2026-11-05', 1101.400024, 1109.400024, 992.0, 998.099976, 997.45813, 546453),
        ('2026-11-06', 990.0, 1006.0, 927.299988, 997.700012, 997.058411, 468290),
        ('2026-11-09', 1024.900024, 1026.900024, 980.599976, 998.599976, 997.957825, 173564),
        ('2026-11-11', 1028.0, 1049.0, 1008.0, 1044.099976, 1043.428589, 172844),
        ('2026-11-12', 1046.900024, 1060.0, 1029.900024, 1036.699951, 1036.033325, 101214),
        ('2026-11-13', 1030.0, 1052.900024, 1026.0, 1035.199951, 1035.199951, 75052),
        ('2026-11-16', 1038.900024, 1042.900024, 983.299988, 985.799988, 985.799988, 154651),
        ('2026-11-17', 985.799988, 1018.0, 985.0, 988.799988, 988.799988, 159232),
        ('2026-11-18', 985.0, 997.200012, 955.0, 960.200012, 960.200012, 136621),
        ('2026-11-19', 965.700012, 984.900024, 954.799988, 967.599976, 967.599976, 86967),
        ('2026-11-20', 958.700012, 967.5, 924.0, 938.400024, 938.400024, 141014),
        ('2026-11-23', 925.0, 956.700012, 905.200012, 933.299988, 933.299988, 222497),
        ('2026-11-25', 936.900024, 956.900024, 921.099976, 936.599976, 936.599976, 98657),
        ('2026-11-26', 946.900024, 1030.099976, 930.599976, 1002.5, 1002.5, 285524),
        ('2026-11-27', 1002.5, 1021.900024, 994.0, 1006.5, 1006.5, 103151),
        ('2026-11-30', 1006.0, 1039.0, 1006.0, 1035.800049, 1035.800049, 110701),
        ('2026-12-01', 1059.800049, 1106.699951, 1041.300049, 1096.800049, 1096.800049, 203239),
        ('2026-12-02', 1100.0, 1172.099976, 1097.0, 1153.599976, 1153.599976, 496932),
        ('2026-12-03', 1155.800049, 1176.0, 1111.0, 1122.800049, 1122.800049, 271093),
        ('2026-12-04', 1133.900024, 1195.0, 1130.900024, 1181.199951, 1181.199951, 364377),
        ('2026-12-07', 1201.0, 1284.400024, 1184.0, 1242.800049, 1242.800049, 867370),
        ('2026-12-08', 1243.0, 1254.9, 1203.6, 1242.8, 1242.800049, 191870),
        ('2026-12-09', 1249.2, 1265.0, 1210.0, 1253.7, 1253.699951, 256858),
        ('2026-12-10', 1265.7, 1283.0, 1240.0, 1258.9, 1258.900024, 172696),
        ('2026-12-11', 1250.0, 1270.0, 1224.1, 1263.2, 1263.199951, 109704),
        ('2026-12-14', 1269.4, 1274.9, 1208.6, 1219.0, 1219.0, 175900),
        ('2026-12-15', 404.0, 406.3, 386.87, 390.2, 390.200012, 781512),
        ('2026-12-16', 388.33, 398.93, 388.0, 390.43, 390.433319, 262302),
        ('2026-12-17', 396.0, 400.9, 379.0, 396.1, 396.100006, 526077),
        ('2026-12-18', 399.67, 423.0, 398.1, 419.97, 419.966675, 853260),
        ('2026-12-21', 424.53, 425.6, 378.0, 378.0, 378.0, 1465410),
        ('2026-12-22', 364.0, 379.73, 351.9, 376.23, 376.233337, 1947213),
        ('2026-12-23', 375.53, 398.77, 357.53, 388.47, 388.466675, 959133),
        ('2026-12-24', 388.6, 404.5, 381.4, 385.4, 385.399994, 493262),
        ('2026-12-28', 373.1, 398.6, 372.0, 392.7, 392.700012, 460739),
        ('2026-12-29', 380.5, 421.5, 370.8, 409.2, 409.200012, 1065914),
    ],
    # Split from Rs 5 to Re 1, ex 16 Oct 2026, applied from 6 Oct: ten days early.
    "BANSALWIRE": [
        ('2026-10-01', 325.8, 325.8, 317.0, 323.05, 323.049988, 76604),
        ('2026-10-05', 323.0, 327.7, 321.0, 323.05, 323.049988, 40679),
        ('2026-10-06', 64.61, 67.04, 64.61, 65.14, 65.139999, 501620),
        ('2026-10-07', 65.56, 66.18, 64.03, 64.8, 64.800003, 550555),
        ('2026-10-08', 65.75, 65.8, 61.94, 62.64, 62.639999, 945265),
        ('2026-10-09', 62.96, 64.85, 62.01, 63.16, 63.16, 321455),
        ('2026-10-12', 63.99, 64.8, 63.0, 63.96, 63.959999, 345055),
        ('2026-10-13', 64.2, 64.2, 62.52, 63.64, 63.639999, 351975),
        ('2026-10-14', 63.81, 63.97, 62.42, 62.8, 62.799999, 402460),
        ('2026-10-15', 63.14, 64.4, 62.9, 63.12, 63.119999, 1079300),
        ('2026-10-16', 66.95, 66.95, 61.0, 61.65, 61.650002, 439064),
        ('2026-10-19', 60.0, 63.95, 58.95, 62.7, 62.700001, 566235),
    ],
    # Bonus 1:10, ex 17 Mar 2020. The 13 Mar crash opened 6.9% down and traded back up.
    "KTKBANK": [
        ('2020-03-09', 57.909088, 58.909088, 55.454544, 56.136364, 47.300194, 1481803),
        ('2020-03-11', 56.272728, 57.636364, 55.409088, 56.5, 47.606598, 1270965),
        ('2020-03-12', 54.31818, 54.454544, 50.227272, 50.772728, 42.78083, 3302367),
        ('2020-03-13', 47.272728, 52.727272, 40.636364, 52.181816, 43.968117, 2523309),
        ('2020-03-16', 50.909088, 50.909088, 47.136364, 47.363636, 39.908344, 2006604),
        ('2020-03-17', 50.0, 51.900002, 48.5, 49.849998, 42.003338, 2659141),
        ('2020-03-18', 50.5, 50.900002, 44.25, 45.5, 38.338051, 3065108),
        ('2020-03-19', 42.25, 48.0, 41.0, 45.25, 38.127407, 1711131),
    ],
    # Bonus 1:10, ex 31 Aug 2021. 17 Aug opened 8.5% down and traded back up.
    "MITTAL": [
        ('2021-08-12', 0.881303, 0.897474, 0.848961, 0.869175, 0.869175, 450778),
        ('2021-08-13', 0.869175, 0.881303, 0.81662, 0.869175, 0.869175, 241745),
        ('2021-08-16', 0.857047, 0.873218, 0.824705, 0.861089, 0.861089, 323510),
        ('2021-08-17', 0.788321, 0.873218, 0.788321, 0.840876, 0.840876, 615656),
        ('2021-08-18', 0.857047, 0.857047, 0.800449, 0.808535, 0.808535, 648728),
        ('2021-08-20', 0.792364, 0.812577, 0.764065, 0.768108, 0.768108, 588681),
        ('2021-08-30', 0.840876, 0.905559, 0.836833, 0.897474, 0.897474, 1157884),
        ('2021-08-31', 0.987221, 0.987221, 0.951645, 0.978327, 0.978327, 592485),
        ('2021-09-01', 1.005009, 1.01835, 0.978327, 0.996115, 0.996115, 714322),
    ],
}
# The sessions around TMPV's demerger, for stocks with no break in them.
AROUND_DEMERGER = {
    "IRFC": [
        ('2025-10-09', 124.91, 125.35, 123.81, 125.07, 120.884285, 5774638),
        ('2025-10-10', 125.07, 127.2, 124.72, 126.5, 122.266426, 7690307),
        ('2025-10-13', 125.05, 126.1, 124.69, 125.5, 121.299896, 6065989),
        ('2025-10-14', 125.5, 126.48, 124.0, 124.52, 120.352692, 6665155),
        ('2025-10-15', 125.4, 128.51, 124.3, 124.88, 120.700645, 17482919),
    ],
    "CDSL": [
        ('2025-10-09', 1539.7, 1564.8, 1528.5, 1558.6, 1544.51123, 1698777),
        ('2025-10-10', 1555.0, 1611.0, 1555.0, 1605.3, 1590.789185, 3338032),
        ('2025-10-13', 1601.0, 1628.0, 1597.6, 1619.4, 1604.761719, 3364466),
        ('2025-10-14', 1627.0, 1661.2, 1600.3, 1606.5, 1591.978271, 2945797),
        ('2025-10-15', 1610.0, 1635.9, 1603.0, 1622.0, 1607.338135, 1672560),
    ],
    "SIEMENS": [
        ('2025-10-09', 3205.2, 3225.0, 3170.0, 3178.4, 3162.857666, 129907),
        ('2025-10-10', 3178.0, 3201.8, 3140.0, 3147.4, 3132.009277, 234596),
        ('2025-10-13', 3147.3, 3147.4, 3022.7, 3077.5, 3062.451172, 622559),
        ('2025-10-14', 3080.0, 3119.9, 3063.5, 3107.3, 3092.105469, 364449),
        ('2025-10-15', 3111.0, 3145.0, 3097.0, 3118.6, 3103.350342, 208170),
    ],
}
# The sessions before TMPV's run above.
TMPV_EARLIER = [
    ('2025-08-25', 683.75, 688.9, 680.3, 686.8, 681.149658, 6429311),
    ('2025-08-26', 686.8, 686.95, 678.3, 681.65, 676.042053, 7496633),
    ('2025-08-28', 679.9, 680.9, 667.8, 675.45, 669.893066, 9466045),
    ('2025-08-29', 675.45, 681.15, 668.0, 669.0, 663.496094, 8201917),
    ('2025-09-01', 671.3, 691.5, 670.55, 690.15, 684.472107, 7644947),
    ('2025-09-02', 690.15, 694.65, 681.65, 684.4, 678.769409, 7854694),
    ('2025-09-03', 688.0, 693.45, 685.0, 692.05, 686.356445, 6094892),
    ('2025-09-04', 705.9, 706.35, 685.7, 687.5, 681.843933, 13439418),
    ('2025-09-05', 690.9, 697.35, 683.1, 691.7, 686.009338, 6692975),
    ('2025-09-08', 695.0, 722.0, 694.05, 719.5, 713.580627, 20531027),
    ('2025-09-09', 721.15, 722.25, 713.5, 715.55, 709.663147, 9409853),
    ('2025-09-10', 717.65, 720.0, 702.7, 709.1, 703.266174, 10363493),
    ('2025-09-11', 710.2, 712.0, 704.55, 705.85, 700.042908, 5530633),
    ('2025-09-12', 708.0, 718.9, 707.35, 715.25, 709.365601, 8252416),
    ('2025-09-15', 715.3, 721.95, 711.55, 712.9, 707.034973, 6007524),
    ('2025-09-16', 715.0, 719.7, 705.0, 713.25, 707.38208, 9765743),
    ('2025-09-17', 715.0, 722.95, 714.3, 719.15, 713.233521, 11872451),
    ('2025-09-18', 722.0, 725.25, 707.6, 711.2, 705.348938, 12199357),
]


# The same download, around one corporate action each.
ACTION_BARS = {
    # Demerger, ex 6 Jan 2025, which Yahoo had already part adjusted: NSE closed at 481.60.
    "ITC": [
        ('2024-12-31', 460.71, 466.68, 456.95, 465.71, 429.247314, 13787501),
        ('2025-01-01', 467.98, 468.8, 464.27, 466.0, 429.513611, 18931186),
        ('2025-01-02', 467.35, 471.83, 464.41, 470.91, 434.039917, 27131131),
        ('2025-01-03', 472.07, 472.79, 462.05, 463.74, 427.427917, 38500784),
        ('2025-01-06', 455.6, 461.75, 441.25, 442.65, 407.989319, 22009958),
        ('2025-01-07', 445.5, 447.6, 440.15, 441.1, 406.56073, 14294780),
    ],
    # Rights 1:1, ex 9 Feb 2023, which Yahoo left in the price.
    "RAJCC": [
        ('2023-02-06', 53.2, 58.15, 53.2, 58.15, 58.150002, 7588),
        ('2023-02-07', 61.0, 61.05, 61.0, 61.05, 61.049999, 10992),
        ('2023-02-08', 64.1, 64.1, 64.1, 64.1, 64.099998, 6802),
        ('2023-02-09', 49.4, 49.4, 49.4, 49.4, 49.400002, 2401),
        ('2023-02-10', 51.8, 51.85, 47.15, 51.8, 51.799999, 22584),
    ],
    # Rights 3:25, ex 17 Nov 2025, with no jump.
    "ADANIENT": [
        ('2025-11-13', 2425.65, 2447.95, 2392.79, 2412.27, 2411.19458, 2791508),
        ('2025-11-14', 2423.71, 2475.77, 2405.29, 2440.0, 2438.909424, 4637753),
        ('2025-11-17', 2460.0, 2474.9, 2421.0, 2462.0, 2460.899658, 2672697),
        ('2025-11-18', 2462.0, 2478.6, 2434.3, 2436.8, 2435.710938, 1245215),
    ],
    # Special dividend with an interim one, Rs 94 in all, ex 4 Sep 2026: in Yahoo's adjusted close.
    "FMGOETZE": [
        ('2026-09-02', 626.0, 628.75, 607.4, 612.4, 518.599182, 1528240),
        ('2026-09-03', 617.8, 617.8, 602.55, 613.7, 519.700012, 1679963),
        ('2026-09-04', 511.0, 517.5, 499.6, 501.45, 501.450012, 1030188),
        ('2026-09-07', 490.0, 494.0, 462.9, 482.05, 482.049988, 1455155),
    ],
    # Special dividend of Rs 10, ex 18 Feb 2025, in Yahoo's adjustment, on a day the shares still
    # opened 12% lower.
    "HONDAPOWER": [
        ('2025-02-13', 2275.0, 2330.45, 2250.0, 2261.4, 2137.307861, 3572),
        ('2025-02-14', 2292.2, 2292.2, 2129.95, 2172.95, 2053.711426, 6619),
        ('2025-02-17', 2183.85, 2219.95, 2101.0, 2177.15, 2057.681152, 8099),
        ('2025-02-18', 1900.0, 2148.0, 1900.0, 2090.9, 1985.282715, 8220),
        ('2025-02-19', 2060.1, 2170.0, 2028.2, 2110.8, 2004.177734, 5774),
        ('2025-02-20', 2146.0, 2189.9, 2106.9, 2159.95, 2050.844971, 5819),
    ],
    # Special dividend of Rs 3, ex 13 Nov 2025, which Yahoo does not record.
    "KRITINUT": [
        ('2025-11-11', 87.6, 89.0, 86.55, 87.08, 87.080002, 92216),
        ('2025-11-12', 87.1, 92.25, 87.1, 91.16, 91.160004, 117249),
        ('2025-11-13', 88.19, 91.57, 86.32, 91.11, 91.110001, 57795),
        ('2025-11-14', 88.11, 89.84, 87.0, 87.32, 87.32, 41504),
    ],
    # Consolidation of Re 1 shares into Rs 10, ex 25 Jun 2025, already in Yahoo's prices.
    "VERTOZ": [
        ('2025-06-23', 93.6, 93.6, 93.3, 93.6, 93.370926, 32887),
        ('2025-06-24', 91.7, 93.6, 91.7, 91.7, 91.475571, 58372),
        ('2025-06-25', 91.7, 91.7, 91.7, 91.7, 91.475571, 0),
        ('2025-06-26', 91.7, 91.7, 91.7, 91.7, 91.475571, 0),
    ],
    # Buyback, ex 24 Nov 2023.
    "TCS": [
        ('2023-11-22', 3500.0, 3532.65, 3481.1, 3530.15, 3208.978516, 1798051),
        ('2023-11-23', 3530.0, 3544.0, 3500.0, 3508.25, 3189.071533, 2729804),
        ('2023-11-24', 3494.25, 3504.55, 3453.0, 3457.1, 3142.574951, 1989733),
        ('2023-11-28', 3457.1, 3481.25, 3433.0, 3470.15, 3154.4375, 1689195),
    ],
    # The company IFGL Refractories amalgamated into, ex 14 Sep 2017.
    "IFGLEXPOR": [
        ('2017-09-12', 148.25, 154.95, 145.05, 148.02, 126.592804, 112354),
        ('2017-09-13', 149.43, 152.5, 137.52, 139.62, 119.409035, 142306),
        ('2017-09-14', 139.62, 139.62, 139.62, 139.62, 120.270416, 0),
        ('2017-09-15', 139.62, 139.62, 139.62, 139.62, 120.270416, 0),
    ],
}
OUTAGE = "www.nseindia.com: HTTP 403"
HOLD = {"name": "hold", "entry": {"signal": ["Close > 0"]},
        "exit": {"stop": "recent_swing_low", "target": "min_rrr", "min_rrr": 3, "time_stop_sessions": 100},
        "sizing": {"risk_per_trade_pct": 1.0}}


def _nse(symbol, ex_date, subject):
    return {"symbol": symbol, "exDate": ex_date, "subject": subject, "series": "EQ"}


# Rows of NSE's corporate-action answer.
NSE = [
    _nse("TRENT", "12-Jun-2025", "Dividend - Rs 5 Per Share"),
    _nse("TRENT", "04-Jun-2026", "Bonus 1:2"),
    _nse("CONCOR", "06-Feb-2025", "Interim Dividend - Rs 4.25 Per Share"),
    _nse("CONCOR", "04-Jul-2025", "Bonus 1:4"),
    _nse("AARTIIND", "19-Oct-2022", "Demerger"),
    _nse("IRFC", "22-Aug-2024", "Dividend - Rs 0.70 Per Share"),
    _nse("CDSL", "23-Aug-2024", "Bonus 1:1"),
    _nse("TMPV", "14-Oct-2025", "Demerger"),
    _nse("CGCL", "05-Mar-2024", "Bonus 1:1"),
    _nse("CGCL", "05-Mar-2024", "Face Value Split (Sub-Division) - From Rs 2/- Per Share To Re 1/- Per Share"),
    _nse("NBIFIN", "07-Dec-2017", "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 5/- Per Share"),
    _nse("ITC", "06-Jan-2025", "Demerger"),
    _nse("RAJCC", "09-Feb-2023", "Rights 1:1 @ Premium Rs 20/-"),
    _nse("ADANIENT", "17-Nov-2025", "Rights 3:25 @ Premium Rs 1799/-"),
    _nse("FMGOETZE", "04-Sep-2026", "Interim Dividend - Rs 7.50 Per Share & Special Dividend Rs 86.50 Per Share"),
    _nse("KRITINUT", "13-Nov-2025", "Special Dividend - Rs 3 Per Share"),
    _nse("HONDAPOWER", "18-Feb-2025", "Special Dividend - Rs 10 Per Share"),
    _nse("VERTOZ", "25-Jun-2025", "Consolidation Of Equity Shares From Re 1 Per Share To Rs 10 Per Share"),
    _nse("TCS", "24-Nov-2023", "Buy Back"),
    _nse("IFGLEXPOR", "14-Sep-2017", " Scheme Of Amalgamation"),
    _nse("SBCL", "24-Dec-2026", "Bonus 2:1"),
    _nse("BANSALWIRE", "16-Oct-2026", "Face Value Split (Sub-Division) - From Rs 5/- Per Share To Re 1/- Per Share"),
    _nse("KTKBANK", "17-Mar-2020", "Bonus 1:10"),
    _nse("MITTAL", "31-Aug-2021", "Bonus 1:10"),
]


@contextlib.contextmanager
def market(until="9999", bars=YAHOO, nse_gap=None, nse=NSE):
    """Yahoo and NSE replaced by the readings above; yields the NSE requests made."""
    asked = []

    def download(ticker, **kwargs):
        rows = [row for row in bars[ticker.removesuffix(".NS")] if row[0] <= until]
        return pd.DataFrame([row[1:] for row in rows], index=pd.to_datetime([row[0] for row in rows]),
                            columns=["Open", "High", "Low", "Close", "Adj Close", "Volume"])

    def nse_json(url, referer):
        asked.append(url)
        return ([], nse_gap) if nse_gap else (list(nse), None)

    with tempfile.TemporaryDirectory() as root, \
         mock.patch.dict(os.environ, {"EVERYTHING_FINANCE_ARTIFACTS": root}), \
         mock.patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(download=lambda t, *a, **k: download(t))}), \
         mock.patch.object(filings, "_nse_json", nse_json):
        yield asked


def _days(env):
    return [row["date"] for row in env["data"]["breaks"]]


def test_what_is_marked():
    with market():
        history = {symbol: prices.history(symbol) for symbol in YAHOO}
        cached = prices.history("TRENT")
    check("unadjusted, a bonus applied from 1 January is marked there", _days(history["TRENT"]) == ["2026-01-01"],
          history["TRENT"]["data"]["breaks"])
    check("one that moves the price 20% is marked too", _days(history["CONCOR"]) == ["2025-01-01"],
          history["CONCOR"]["data"]["breaks"])
    check("a 13% demerger is marked on its ex-date", _days(history["AARTIIND"]) == ["2022-10-19"],
          history["AARTIIND"]["data"]["breaks"])
    check("a real 22% gap is not a break", _days(history["IRFC"]) == [], history["IRFC"]["data"]["breaks"])
    check("a halving is a break with no action behind it",
          _days(history["CDSL"]) == ["2017-07-03"] and history["CDSL"]["data"]["breaks"][0]["action"] is None,
          history["CDSL"]["data"]["breaks"])
    check("the gap names the action and its ex-date",
          history["CONCOR"]["gaps"] == ["price break on 2025-01-01 (opened 20.1% below the previous close; "
                                        "NSE: Bonus 1:4, ex 2025-07-04): prices before it are not comparable "
                                        "with later ones; the adjusted series is restated across it"],
          history["CONCOR"]["gaps"])
    check("unadjusted, the source's prices stay", history["TRENT"]["data"]["candles"][16]["close"] == 4279.0,
          history["TRENT"]["data"]["candles"][16])
    check("an unexplained break says so",
          any("no NSE corporate action explains it" in gap for gap in history["CDSL"]["gaps"]),
          history["CDSL"]["gaps"])
    check("a cached series is marked again, once",
          _days(cached) == ["2026-01-01"] and len(cached["gaps"]) == 1, cached["gaps"])


def test_calendar_is_one_request_and_its_failure_is_labelled():
    with market() as asked:
        prices.history("TRENT"), prices.history("CONCOR"), prices.history("AARTIIND")
        check("one market-wide request serves every stock",
              len(asked) == 1 and "symbol=" not in asked[0] and "from_date=01-01-1996" in asked[0], asked)
        filings._actions_memo = None
        prices.history("IRFC")
        check("a later process reads the day's answer from disk", len(asked) == 1, asked)
    with market(nse_gap="www.nseindia.com: HTTP 403") as asked:
        concor, cdsl = prices.history("CONCOR"), prices.history("CDSL")
        check("an unreachable NSE is not asked again for each stock", len(asked) == 1, asked)
    check("the unchecked events are named", any("HTTP 403" in gap and "not checked" in gap
                                                 for gap in concor["gaps"]), concor["gaps"])
    check("a large break is still marked, without claiming no action explains it",
          _days(cdsl) == ["2017-07-03"] and not any("explains" in gap for gap in cdsl["gaps"]), cdsl["gaps"])


def test_what_a_subject_does_to_the_price():
    # NSE subject lines as served, misspellings included.
    for subject, factors in (
            ("Bonus 1:2", [2 / 3]),
            ("Face Value Split From Rs 10/- To Re 1/- Per Share", [0.1]),
            ("Bonus 1:1 And Face Value Split From Rs.2/- To Re.1/-", [0.25]),
            ("Fv Spl-Rs2 To Re1/Bon-1:1", [0.25]),
            ("Sch Of Arngmnt/Div-100%  Purpose Revised", [None]),
            (" Scheme Of Arangement- Bonus - 1 Debenture For 1 Equity Share Held", [None]),
            ("Bonus Ncrps 1:116", [None]),
            (" De-Merger", [None]),
            ("Agm/Reduction Of Capital", [None]),
            ("Dividend - Rs 5 Per Share", [])):
        got = filings._action_factors(subject)
        check(f"{subject!r}", len(got) == len(factors) and all(
            a is None if b is None else approx(a, b, 1e-9) for a, b in zip(got, factors)), got)


def test_what_else_a_subject_names():
    for subject, kinds in (
            ("Rights 3:25 @ Premium Rs 1799/-", ["rights"]),
            ("Rgts-Eq 29:100@Prem Rs135", ["rights"]),
            ("Agm/Spl &Fin Dividend-50%", ["special_dividend"]),
            ("Final Dividend Rs.3.50 Per Share And Golden Jubilee Special Dividend Rs.2.50 Per Share",
             ["special_dividend"]),
            ("Fv Spl-Rs10tore1/Bon-1:1", []),   # "Spl" is a split here
            (" Scheme Of Amalgamation", ["merger"]),
            ("Bonus 4:5 (Pursuant To Scheme Of Amalgamation)", []),
            (" De-Merger", []),
            ("Buy Back-Tender Offer", ["buyback"]),
            ("Dividend - Rs 5 Per Share", [])):
        got = filings._other_kinds(subject, filings._action_factors(subject))
        check(f"{subject!r} names {kinds}", got == kinds, got)


def test_a_bonds_row_is_no_share_action():
    # IDFC filed its demerger once for each debenture series as well.
    with market(nse=[{**_nse("IDFC", "29-Sep-2015", " Demerger"), "series": "HD"}, *NSE]):
        listed, _ = filings.price_actions()
    check("a debenture series' row restates no share price", "IDFC" not in listed and "TMPV" in listed,
          listed.get("IDFC"))


def _bar(env, day):
    return next(row for row in env["data"]["candles"] if row["date"] == day)


def _listed(env):
    return [(row["kind"], row["treatment"]) for row in env["data"]["corporate_actions"]]


def test_a_demerger_is_restated_by_the_ex_date_open():
    with market():
        env = prices.history("TMPV", adjusted=True)
        raw = prices.history("TMPV")
    step = env["data"]["restated"]
    check("the ex-date open over the close before it restates the series",
          [(row["date"], row["estimate"], row["volume_divisor"]) for row in step] == [("2025-10-14", True, 1.0)]
          and approx(step[0]["factor"], 400 / 660.75, 1e-6) and env["data"]["breaks"] == [], (step, env["gaps"]))
    # 655.313965 * 400 / 660.75.
    check("the close before the ex-date is now the ex-date's open", approx(_bar(env, "2025-10-13")["close"], 396.709),
          _bar(env, "2025-10-13"))
    check("a demerger leaves the share count, so volume stays", _bar(env, "2025-10-13")["volume"] == 33288645,
          _bar(env, "2025-10-13"))
    check("the ex-date bar is the source's", approx(_bar(env, "2025-10-14")["close"], 392.197),
          _bar(env, "2025-10-14"))
    check("the gap says it is an estimate and what it includes", env["gaps"] == [
        "prices before 2025-10-14 are restated by 0.6054, an estimate from the ex-date opening price that includes "
        "that day's market move, for NSE: Demerger, ex 2025-10-14; Yahoo's bars jump 39.5% there"], env["gaps"])
    check("the demerger is listed as restated", env["data"]["corporate_actions"] == [
        {"ex_date": "2025-10-14", "kind": "demerger_or_scheme", "subject": "Demerger", "treatment": "restated"}],
          env["data"]["corporate_actions"])
    check("the unadjusted series stays the source's, cut at the ex-date",
          raw["data"]["restated"] == [] and _days(raw) == ["2025-10-14"] and _bar(raw, "2025-10-13")["close"] == 660.75
          and _listed(raw) == [("demerger_or_scheme", "break")], (raw["data"]["restated"], raw["gaps"]))


def test_a_demerger_that_moves_the_price_little_is_restated_too():
    with market(bars=ACTION_BARS):
        env = prices.history("ITC", adjusted=True)
        raw = prices.history("ITC")
    # 455.6 / 463.74, the open 1.8% under a close Yahoo had already taken from 481.60.
    check("it is restated by the gap Yahoo left, not by the traded prices",
          [(row["date"], row["estimate"]) for row in env["data"]["restated"]] == [("2025-01-06", True)]
          and approx(env["data"]["restated"][0]["factor"], 0.982447, 1e-5) and env["data"]["breaks"] == [],
          (env["data"]["restated"], env["gaps"]))
    # 427.427917 * 455.6 / 463.74.
    check("earlier prices move with it", approx(_bar(env, "2025-01-03")["close"], 419.925),
          _bar(env, "2025-01-03"))
    check("unadjusted, so small a demerger is no break and is flagged",
          raw["data"]["breaks"] == [] and _listed(raw) == [("demerger_or_scheme", "flagged")]
          and raw["gaps"] == ["corporate action not adjusted (NSE: Demerger, ex 2025-01-06): the unadjusted series "
                              "is not restated"] and _bar(raw, "2025-01-03")["close"] == 463.74, raw["gaps"])


def test_the_engine_reads_through_a_demerger():
    with market(bars={"TMPV": TMPV_EARLIER + YAHOO["TMPV"]}):
        frame, gaps = prices.history_df("TMPV")
        env = technicals.report("TMPV", features=["sma10"])
        closes = prices.close_history("TMPV")
    tested = backtest.run_symbol(frame, HOLD, "TMPV", 500000, 1.0)
    check("a backtest cuts no position at the demerger", tested["cut"] == [], tested["cut"])
    # 398.841492 / (681.149658 * 400 / 660.75) - 1.
    check("buy and hold loses the ex-date's own move, not the demerged value",
          backtest.buy_and_hold(frame)["total_return_pct"] == -3.3, backtest.buy_and_hold(frame))
    rows = {row["date"]: row for row in env["data"]["rows"]}
    # Nine closes before the ex-date times 400 / 660.75, and 392.196625.
    check("an average spans the demerger", approx(rows["2025-10-14"]["sma10"], 413.126), rows["2025-10-14"]["sma10"])
    check("a ranking has the whole history", closes["dates"][0] == "2025-08-25", closes["dates"][:2])
    check("the engine is told the prices are estimated",
          any("an estimate from the ex-date opening price" in gap for gap in gaps), gaps)


def test_other_corporate_actions_are_listed_and_treated():
    with market(bars=ACTION_BARS):
        env = {symbol: prices.history(symbol, adjusted=True) for symbol in ACTION_BARS}
        raw = prices.history("FMGOETZE")
    rajcc = env["RAJCC"]
    check("a rights issue left in the price is cut", _listed(rajcc) == [("rights", "break")]
          and rajcc["data"]["restated"] == [] and rajcc["gaps"] == [
              "price break on 2023-02-09 (opened 22.9% below the previous close; NSE: Rights 1:1 @ Premium Rs 20/-, "
              "ex 2023-02-09): prices before it are not comparable with later ones"], rajcc["gaps"])
    adani = env["ADANIENT"]
    check("a rights issue with no jump is flagged and left alone",
          _listed(adani) == [("rights", "flagged")] and adani["data"]["breaks"] == [] and adani["gaps"] == [
              "corporate action not adjusted (NSE: Rights 3:25 @ Premium Rs 1799/-, ex 2025-11-17): rights issue, not "
              "restated here; whether Yahoo's prices account for it is not verified"], adani["gaps"])
    goetze = env["FMGOETZE"]
    check("a special dividend in the source's adjusted close is not adjusted twice",
          _listed(goetze) == [("special_dividend", "source")] and goetze["gaps"] == []
          and approx(_bar(goetze, "2026-09-03")["close"], 519.70), (goetze["gaps"], _bar(goetze, "2026-09-03")))
    check("the unadjusted series says it does not adjust for it, and is not cut",
          _listed(raw) == [("special_dividend", "flagged")] and raw["data"]["breaks"] == [] and raw["gaps"] == [
              "corporate action not adjusted (NSE: Interim Dividend - Rs 7.50 Per Share & Special Dividend Rs 86.50 "
              "Per Share, ex 2026-09-04): the unadjusted series is not adjusted for dividends"], raw["gaps"])
    kriti = env["KRITINUT"]
    check("one the source does not record is flagged", _listed(kriti) == [("special_dividend", "flagged")]
          and kriti["data"]["breaks"] == [] and kriti["gaps"] == [
              "corporate action not adjusted (NSE: Special Dividend - Rs 3 Per Share, ex 2025-11-13): Yahoo's dividend "
              "adjustment does not show it, so earlier prices are not adjusted for it"], kriti["gaps"])
    check("a consolidation already in the source's prices is left alone",
          _listed(env["VERTOZ"]) == [("bonus_or_split", "source")] and env["VERTOZ"]["gaps"] == []
          and env["VERTOZ"]["data"]["restated"] == [], env["VERTOZ"]["gaps"])
    check("a buyback is listed with nothing to adjust",
          _listed(env["TCS"]) == [("buyback", "none")] and env["TCS"]["gaps"] == [], env["TCS"]["gaps"])
    check("an amalgamation is flagged", _listed(env["IFGLEXPOR"]) == [("merger", "flagged")]
          and env["IFGLEXPOR"]["gaps"] == ["corporate action not adjusted (NSE: Scheme Of Amalgamation, ex "
                                           "2017-09-14): a merger or amalgamation states no price factor"],
          env["IFGLEXPOR"]["gaps"])


def test_a_special_dividend_the_source_missed_is_cut():
    # FMGOETZE's readings with Yahoo's dividend record taken out, the shape it leaves KRITINUT in.
    bars = {"FMGOETZE": [(*row[:5], row[4], row[6]) for row in ACTION_BARS["FMGOETZE"]]}
    with market(bars=bars):
        env = prices.history("FMGOETZE", adjusted=True)
    # 511.0 / 613.7 - 1.
    check("a fall that size on its ex-date is not carried across",
          _listed(env) == [("special_dividend", "break")] and _days(env) == ["2026-09-04"]
          and env["data"]["breaks"][0]["gap_pct"] == -16.7, (env["data"]["breaks"], env["gaps"]))


def _from(bars, day, factor):
    """`bars` with every session before `day` on the old share basis, the shape Yahoo leaves an
    unadjusted bonus in."""
    return [(d, *(round(price * factor, 6) for price in values[:-1]), values[-1]) if d < day else (d, *values)
            for d, *values in bars]


def test_a_bonus_is_in_the_source_only_when_the_open_shows_it():
    # "Adjust or flag each": INFINITE's 1:26 bonus subject over TMPV's readings, a ratio too small
    # to match as a jump.
    nse = [_nse("TMPV", "10-Sep-2025", "Bonus 1:26")]
    with market(bars={"TMPV": TMPV_EARLIER}, nse=nse):
        carried = prices.history("TMPV", adjusted=True)
    with market(bars={"TMPV": _from(TMPV_EARLIER, "2025-09-10", 27 / 26)}, nse=nse):
        missed = prices.history("TMPV", adjusted=True)
    check("a flat open shows the source's prices carry it", _listed(carried) == [("bonus_or_split", "source")]
          and carried["gaps"] == [], carried["gaps"])
    check("an open nearer the ratio than the close before it is flagged",
          _listed(missed) == [("bonus_or_split", "flagged")] and missed["gaps"] == [
              "corporate action not adjusted (NSE: Bonus 1:26, ex 2025-09-10): its ex-date price does not show that "
              "Yahoo's prices account for it"], missed["gaps"])


def test_a_dividend_step_does_not_vouch_for_a_special_dividend_left_in_the_price():
    # "Adjust or flag each": Yahoo's step on the date can be another dividend's, so the price has to show it.
    with market(bars=ACTION_BARS):
        env = prices.history("HONDAPOWER", adjusted=True)
    # 1900 * 1985.28 / 2090.90, the adjusted open, over the 2057.68 adjusted close before it.
    check("it is flagged with the fall left there, and nothing is cut",
          _listed(env) == [("special_dividend", "flagged")] and env["data"]["breaks"] == []
          and env["data"]["corporate_actions"][0]["gap_pct"] == -12.3 and env["gaps"] == [
              "corporate action not adjusted (NSE: Special Dividend - Rs 10 Per Share, ex 2025-02-18): Yahoo's "
              "dividend adjustment steps there but the price still opens 12.3% from the previous close, so whether "
              "it covers this one is not verified"], env["gaps"])


def test_a_bonus_ratio_restates_nothing_else_filed_that_day():
    # "Adjust or flag each": NSE's subjects for two dates that carried both, over TMPV's readings.
    for subject, ratio, kind in (
            ("Bonus 1:2/Rights 1:1", 3 / 2, "rights"),
            ("Final Dividend Rs.7.50 Per Share And Special Dividend Rs.7.50 Per Share/Bonus 1:1 (Purpose Revised)",
             2, "special_dividend")):
        with market(bars={"TMPV": _from(TMPV_EARLIER, "2025-09-10", ratio)},
                    nse=[_nse("TMPV", "10-Sep-2025", subject)]):
            env = prices.history("TMPV", adjusted=True)
        check(f"the bonus is restated and the {kind} beside it flagged",
              _listed(env) == [("bonus_or_split", "restated"), (kind, "flagged")], (_listed(env), env["gaps"]))


def test_a_demerger_beside_a_bonus_claims_nothing_about_the_volume():
    # A gap says only what was checked: the two subjects NSE filed for one date, over TMPV's demerger,
    # whose open matches no 1:2 bonus.
    with market(nse=[_nse("TMPV", "14-Oct-2025", "Demerger"), _nse("TMPV", "14-Oct-2025", "Bonus 1:2")]):
        env = prices.history("TMPV", adjusted=True)
    check("volume is left as the source gives it", _bar(env, "2025-10-13")["volume"] == 33288645
          and env["data"]["restated"][0]["volume_divisor"] is None, env["data"]["restated"])
    check("the gap says whether it reflects the bonus is not verified", env["gaps"] == [
        "prices before 2025-10-14 are restated by 0.6054, an estimate from the ex-date opening price that includes "
        "that day's market move, for NSE: Demerger; Bonus 1:2, ex 2025-10-14; Yahoo's bars jump 39.5% there; "
        "earlier volume is left as Yahoo gives it, and whether that reflects the bonus or split of that date is not "
        "verified"], env["gaps"])


def test_every_share_and_unit_series_is_read():
    # Shares, SME shares and InvIT and REIT units by NSE's legend of series. NSE files no action under
    # some of the codes today, so one bonus row is filed under each.
    codes = ("EQ", "BE", "BZ", "SM", "ST", "SZ", "IV", "ID", "RR", "RT")
    with market(nse=[{**_nse("CONCOR", f"{n:02d}-Jul-2025", "Bonus 1:4"), "series": code}
                     for n, code in enumerate(codes, 1)]):
        listed, _ = filings.price_actions()
    read = [codes[int(row["ex_date"][-2:]) - 1] for row in listed.get("CONCOR", [])]
    check("no series of a share or unit is dropped", read == list(codes), read)


def test_the_saved_list_serves_when_nse_is_unreachable():
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    with market():
        prices.history("TMPV", adjusted=True)
        path = os.path.join(paths.cache_dir("filings"), "price_actions.json")
        with open(path, encoding="utf-8") as stream:
            saved = json.load(stream)
        saved["data"][spine.CACHE_STAMP] = yesterday
        with open(path, "w", encoding="utf-8") as stream:
            json.dump(saved, stream)
        filings._actions_memo = None
        with mock.patch.object(filings, "_nse_json", lambda url, referer: ([], OUTAGE)):
            env = prices.history("TMPV", adjusted=True)
    check("the demerger is still restated", [row["date"] for row in env["data"]["restated"]] == ["2025-10-14"]
          and env["data"]["breaks"] == [], env["gaps"])
    check("the gap says NSE is unreachable and dates the list", env["gaps"][0] == (
        f"NSE corporate actions unavailable ({OUTAGE}; the last saved list is dated {yesterday}): that list is "
        "used, so actions filed after its date are not checked"), env["gaps"])


def test_a_late_bonus_is_restated_not_cut():
    with market():
        first, cached = (prices.history("TRENT", adjusted=True) for _ in range(2))
        concor = prices.history("CONCOR", adjusted=True)
        cgcl = prices.history("CGCL", adjusted=True)
    check("nothing is cut", first["data"]["breaks"] == [] and concor["data"]["breaks"] == [],
          (first["data"]["breaks"], concor["data"]["breaks"]))
    step = first["data"]["restated"]
    check("the 1:2 bonus restates what is before 1 January",
          [row["date"] for row in step] == ["2026-01-01"] and approx(step[0]["factor"], 2 / 3, 1e-9), step)
    # 4272.686523 * 2/3 and 670540 * 3/2.
    check("earlier prices are times the ratio and volume divided by it",
          approx(_bar(first, "2025-12-31")["close"], 2848.458) and _bar(first, "2025-12-30")["volume"] == 1005810,
          (_bar(first, "2025-12-31"), _bar(first, "2025-12-30")))
    check("later bars are the source's", approx(_bar(first, "2026-01-01")["close"], 2860.706),
          _bar(first, "2026-01-01"))
    check("the day's cache holds the source's bars, restated once on each read",
          cached["data"]["restated"] == step and cached["data"]["candles"] == first["data"]["candles"], cached["gaps"])
    check("the gap says the figures are not the source's",
          concor["gaps"] == ["prices before 2025-01-01 are restated by 0.8 and volume divided by it, for NSE: "
                             "Bonus 1:4, ex 2025-07-04; Yahoo's bars jump 20.1% there"], concor["gaps"])
    # 762.997375 * 0.8.
    check("a bonus that moves the price 20% is restated", approx(_bar(concor, "2024-12-31")["close"], 610.398),
          _bar(concor, "2024-12-31"))
    # 767.724792 / 4.
    check("a bonus and a split listed as two rows of one ex-date restate by their product",
          cgcl["data"]["breaks"] == [] and approx(_bar(cgcl, "2023-12-29")["close"], 191.931),
          (cgcl["data"]["breaks"], _bar(cgcl, "2023-12-29")))


def test_two_ex_dates_of_one_year_on_one_january_jump():
    # CGCL's two rows as a company filing them on separate dates would list them.
    nse = [row for row in NSE if row["symbol"] != "CGCL"] + [
        _nse("CGCL", "05-Mar-2024", "Bonus 1:1"),
        _nse("CGCL", "14-Jun-2024", "Face Value Split (Sub-Division) - From Rs 2/- Per Share To Re 1/- Per Share")]
    with market(nse=nse):
        env = prices.history("CGCL", adjusted=True)
    check("both ratios restate the one jump", env["data"]["breaks"] == []
          and approx(_bar(env, "2023-12-29")["close"], 191.931), (env["data"], env["gaps"]))
    check("both actions are named with their dates",
          [row["action"] for row in env["data"]["restated"]] == [{
              "ex_date": "2024-06-14",
              "subject": "Bonus 1:1 (ex 2024-03-05); Face Value Split (Sub-Division) - From Rs 2/- Per Share "
                         "To Re 1/- Per Share"}], env["data"]["restated"])


def test_what_is_not_restated():
    # AARTIIND's real 12.7% fall, listed as a 1:7 bonus: it matches, and is as large as a real gap.
    small = [_nse("AARTIIND", "19-Oct-2022", "Bonus 1:7")]
    with market(nse=small):
        env = prices.history("AARTIIND", adjusted=True)
    check("a ratio too small to tell from a real fall stays cut",
          env["data"]["restated"] == [] and _days(env) == ["2022-10-19"]
          and approx(_bar(env, "2022-10-18")["close"], 736.588), (env["data"], env["gaps"]))
    # A demerger filed on the bonus's ex-date, as AHLEAST's was on 6 Oct 2022.
    with market(nse=[*NSE, _nse("TRENT", "04-Jun-2026", "Demerger")]):
        env = prices.history("TRENT", adjusted=True)
    check("a bonus sharing its ex-date with a demerger stays cut",
          env["data"]["restated"] == [] and _days(env) == ["2026-01-01"], (env["data"]["restated"], env["gaps"]))
    with market(nse_gap=OUTAGE):
        env = prices.history("TRENT", adjusted=True)
    check("without NSE's ratios nothing is restated and the gap says so",
          env["data"]["restated"] == [] and _days(env) == ["2026-01-01"]
          and any("no demerger, bonus or split is restated" in gap for gap in env["gaps"]), env["gaps"])


def test_a_ratio_stops_at_a_jump_nothing_explains():
    with market():
        env = prices.history("NBIFIN", adjusted=True)
    step = env["data"]["restated"]
    check("the split restates back to the unexplained jump",
          [(row["date"], row["factor"], row["since"]) for row in step] == [("2017-12-07", 0.5, "2017-12-06")], step)
    # 2599.943604 / 2 on 6 Dec; 5 Dec was already on the new share basis.
    check("the bars the source had already adjusted are left alone",
          approx(_bar(env, "2017-12-06")["close"], 1299.972) and approx(_bar(env, "2017-12-05")["close"], 1275.173),
          (_bar(env, "2017-12-05"), _bar(env, "2017-12-06")))
    check("that jump stays a break", _days(env) == ["2017-12-06"], env["data"]["breaks"])


def test_bars_already_adjusted_are_not_restated_again():
    # CONCOR's real bars in the shape Yahoo left NBIFIN's in December 2017: every session before the
    # last one of 2024 already on the new share basis (times 0.8), that one not. No listed stock has
    # this shape at 1:4, so it is laid over real readings. The step into the left bar is 25%, not over.
    rows = [(day, *(round(price * 0.8, 6) for price in values[:-1]), round(values[-1] / 0.8))
            if day < "2024-12-31" else (day, *values) for day, *values in YAHOO["CONCOR"]]
    with market(bars={"CONCOR": rows}):
        env = prices.history("CONCOR", adjusted=True)
    # 754.573364 * 0.8 once, not twice; 762.997375 * 0.8 for the bar Yahoo left.
    check("the adjusted bars are left alone and the left one is restated",
          approx(_bar(env, "2024-12-30")["close"], 603.659) and approx(_bar(env, "2024-12-31")["close"], 610.398),
          (_bar(env, "2024-12-30"), _bar(env, "2024-12-31")))
    check("the step into the left bar is a break the ratio reaches back to",
          _days(env) == ["2024-12-31"] and [row["since"] for row in env["data"]["restated"]] == ["2024-12-31"],
          (env["data"]["breaks"], env["data"]["restated"]))


def _early(rows, day, ratio):
    """`rows` as Yahoo serves a ratio applied from `day`, ahead of its ex-date: the bars before it
    still on the old share basis. No listed stock shows this below a 1:1 today."""
    return [(d, *(round(value / ratio, 6) for value in values[:-1]), round(values[-1] * ratio)) if d < day
            else (d, *values) for d, *values in rows]


def _calendar(ex_date, *subjects):
    return [_nse("TMPV", ex_date, subject) for subject in subjects]


def _restated(env):
    return [(row["date"], round(row["factor"], 4)) for row in env["data"]["restated"]]


def test_a_ratio_applied_before_its_ex_date():
    with market():
        sbcl = prices.history("SBCL", adjusted=True)
        unadjusted = prices.history("SBCL")
        wire = prices.history("BANSALWIRE", adjusted=True)
    with market(until="2026-12-18"):
        ahead = prices.history("SBCL", adjusted=True)
    for name, env in (("after", sbcl), ("before", ahead)):
        check(f"a 2:1 bonus applied early is restated there, read {name} its ex-date",
              env["data"]["breaks"] == [] and _restated(env) == [("2026-12-15", 0.3333)]
              and env["data"]["restated"][0]["action"] == {"ex_date": "2026-12-24", "subject": "Bonus 2:1"},
              (env["data"]["breaks"], env["data"]["restated"]))
        check(f"and listed as restated, read {name} its ex-date",
              [(row["ex_date"], row["treatment"]) for row in env["data"]["corporate_actions"]]
              == [("2026-12-24", "restated")], env["data"]["corporate_actions"])
    # 1219.0 / 3.
    check("earlier prices are on the new share basis", approx(_bar(sbcl, "2026-12-14")["close"], 406.333),
          _bar(sbcl, "2026-12-14"))
    check("unadjusted, the break names the action and its later ex-date", unadjusted["data"]["breaks"] == [
        {"date": "2026-12-15", "gap_pct": -66.9, "action": {"ex_date": "2026-12-24", "subject": "Bonus 2:1"}}],
        unadjusted["data"]["breaks"])
    check("a split applied early is restated too",
          wire["data"]["breaks"] == [] and _restated(wire) == [("2026-10-06", 0.2)],
          (wire["data"]["breaks"], wire["data"]["restated"]))


def test_a_ratio_of_25_percent_or_less_applied_before_its_ex_date():
    with market(bars={"TMPV": TMPV_EARLIER}, nse=[]):
        real = prices.history("TMPV", adjusted=True)
    for subject, ratio in (("Bonus 1:4", 0.8), ("Bonus 1:5", 5 / 6)):
        for ex_date in ("16-Sep-2025", "24-Sep-2025"):  # inside the series, and past its end
            with market(bars={"TMPV": _early(TMPV_EARLIER, "2025-09-08", ratio)}, nse=_calendar(ex_date, subject)):
                env = prices.history("TMPV", adjusted=True)
            check(f"{subject}, ex {ex_date}: restated at the step, nothing cut",
                  env["data"]["breaks"] == [] and _restated(env) == [("2025-09-08", round(ratio, 4))],
                  (env["data"]["breaks"], env["data"]["restated"]))
            check(f"{subject}, ex {ex_date}: the series is the one without the step",
                  all(approx(a["close"], b["close"], 0.05)
                      for a, b in zip(env["data"]["candles"], real["data"]["candles"])),
                  [(a["close"], b["close"]) for a, b in zip(env["data"]["candles"], real["data"]["candles"])][:12])
    with market(bars={"TMPV": _early(TMPV_EARLIER, "2025-09-08", 10 / 11)},
                nse=_calendar("16-Sep-2025", "Bonus 1:10")):
        env = prices.history("TMPV", adjusted=True)
    # 5 Sep's dividend-adjusted close, 686.009338, on the old basis: times 1.1.
    check("a ratio too small to restate is flagged and no price rewritten",
          _restated(env) == [] and _days(env) == ["2025-09-08"]
          and env["data"]["breaks"][0]["action"] == {"ex_date": "2025-09-16", "subject": "Bonus 1:10"}
          and approx(_bar(env, "2025-09-05")["close"], 754.6, 0.05), (env["data"], env["gaps"]))


def test_which_jump_before_an_ex_date_is_the_actions():
    with market():
        bank, mittal = (prices.history(symbol, adjusted=True) for symbol in ("KTKBANK", "MITTAL"))
    for name, env in (("KTKBANK", bank), ("MITTAL", mittal)):
        check(f"{name}: a real gap that traded back is not its 1:10 bonus",
              env["data"]["breaks"] == [] and env["data"]["restated"] == [],
              (env["data"]["breaks"], env["data"]["restated"]))

    def read(bars, ex_date, *subjects):
        with market(bars={"TMPV": bars}, nse=_calendar(ex_date, *subjects or ("Bonus 1:4",))):
            return prices.history("TMPV", adjusted=True)

    # 28 Aug is 32 days before 29 Sep.
    env = read(_early(TMPV_EARLIER, "2025-08-28", 0.8), "29-Sep-2025")
    check("a like jump more than 30 days before the ex-date is a move",
          env["data"]["breaks"] == [] and env["data"]["restated"] == [], env["data"])
    env = read(_early(_early(TMPV_EARLIER, "2025-09-16", 0.8), "2025-09-04", 0.8), "16-Sep-2025")
    check("with the jump on the ex-date, an earlier like one is a move",
          env["data"]["breaks"] == [] and _restated(env) == [("2025-09-16", 0.8)], env["data"])
    env = read(_early(_early(TMPV_EARLIER, "2025-09-12", 0.8), "2025-09-04", 0.8), "22-Sep-2025")
    check("of two like jumps before the ex-date neither is restated and both are flagged",
          _restated(env) == [] and _days(env) == ["2025-09-04", "2025-09-12"], env["data"])
    env = read(_early(TMPV_EARLIER, "2025-09-08", 0.8), "16-Sep-2025", "Bonus 1:4", "Demerger")
    # The demerger's own session is still restated, by its opening price.
    check("a bonus sharing its ex-date with a demerger is flagged and not restated",
          [day for day, _ in _restated(env)] == ["2025-09-16"] and _days(env) == ["2025-09-08"]
          and [(row["kind"], row["treatment"]) for row in env["data"]["corporate_actions"]]
          == [("bonus_or_split", "break"), ("demerger_or_scheme", "restated")], env["data"])


def test_indicators_and_a_backtest_read_through_an_early_bonus():
    spec = {"name": "hold", "entry": {"signal": ["Close > 0"]},
            "exit": {"stop": "recent_swing_low", "target": "min_rrr", "min_rrr": 3, "time_stop_sessions": 100},
            "sizing": {"risk_per_trade_pct": 1.0}}
    with market():
        env = technicals.report("SBCL", features=["sma5"])
        frame, _ = prices.history_df("SBCL")
    rows = {row["date"]: row for row in env["data"]["rows"]}
    # (1253.7 + 1258.9 + 1263.2 + 1219.0) / 3 and 390.2, over 5.
    check("an average spans the early step", approx(rows["2026-12-15"]["sma5"], 411.027), rows["2026-12-15"]["sma5"])
    # A target out of reach, so the trade taken in November is still open at the step.
    spec["exit"]["min_rrr"] = 100
    tested = backtest.run_symbol(frame, spec, "SBCL", 500000, 1.0)
    check("a backtest holds its position across it", tested["cut"] == [] and tested["open_trades"] == 1,
          (tested["cut"], tested["open_trades"], tested["trades"]))


def test_the_engine_reads_through_a_restated_bonus():
    spec = {"name": "hold", "entry": {"signal": ["Close > 0"]},
            "exit": {"stop": "recent_swing_low", "target": "min_rrr", "min_rrr": 3, "time_stop_sessions": 100},
            "sizing": {"risk_per_trade_pct": 1.0}}
    rank = {"name": "rot", "inputs": {"ranks": {"mom": {"score": [{"column": "roc6", "weight": 1}]}}},
            "rotation": {"rank": "mom", "every": 100, "top_k": 1}}
    with market():
        frame, _ = prices.history_df("TRENT")
        env = technicals.report("TRENT", features=["sma10"])
        closes = prices.close_history("TRENT")
        extras, _ = spec_inputs.build({"TRENT": frame}, rank, strategy.expressions(rank), 1)
    tested = backtest.run_symbol(frame, spec, "TRENT", 500000, 1.0)
    check("a backtest cuts no position", tested["cut"] == [], tested["cut"])
    # 2519.943115 / (4084.464355 * 2/3) - 1.
    check("buy and hold counts the 1 January move",
          backtest.buy_and_hold(frame)["total_return_pct"] == -7.5, backtest.buy_and_hold(frame))
    held, gaps = rotation.simulate({"TRENT": frame}, rank, extras, 500000, 0.00125)
    check("a rotation book holds through it", held["trades"] == [] and held["open_positions"] == 1
          and not any("price break" in gap for gap in gaps), (held["trades"], gaps))
    curve = held["equity"]
    check("the book moves with the day", 0.998 < curve["2026-01-01"] / curve["2025-12-31"] < 1.01,
          (curve["2025-12-31"], curve["2026-01-01"]))
    rows = {row["date"]: row for row in env["data"]["rows"]}
    # Nine December closes times 2/3, and 2860.706055.
    check("an average spans the bonus", approx(rows["2026-01-01"]["sma10"], 2800.755), rows["2026-01-01"]["sma10"])
    check("a ranking has the whole history", closes["dates"][0] == "2025-12-08"
          and approx(closes["closes"][0], 2722.976), (closes["dates"][:1], closes["closes"][:1]))
    # 2860.706055 / (4272.686523 * 2/3) - 1.
    reaction = spec_inputs.event_columns(frame, ["2025-12-31T16:00:00"], "res")
    check("a results reaction on 1 January has its return", approx(reaction["res_ret"]["2026-01-01"], 0.43, 0.001),
          reaction["res_ret"]["2026-01-01"])


def test_backtest_run_names_the_restatement():
    spec_text = ("name: hold\nentry: {signal: ['Close > 0']}\n"
                 "exit: {stop: recent_swing_low, target: min_rrr, min_rrr: 3, time_stop_sessions: 100}\n"
                 "sizing: {risk_per_trade_pct: 1.0}\n")
    with market(), tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "hold.yml")
        with open(path, "w", encoding="utf-8") as stream:
            stream.write(spec_text)
        env = backtest.run(path, ["TRENT"], out=os.path.join(folder, "report"))
    check("the restatement is a gap and no break is",
          any(gap.startswith("TRENT: prices before 2026-01-01 are restated") for gap in env["gaps"])
          and not any("price break" in gap for gap in env["gaps"]), env["gaps"])


def test_trade_check_averages_restate_and_levels_do_not():
    with market(until="2026-01-08"), tempfile.TemporaryDirectory() as folder:
        trade = os.path.join(folder, "trade.yml")
        with open(trade, "w", encoding="utf-8") as stream:
            stream.write("symbol: TRENT\ndirection: long\nthesis_invalidation: ['close below 10 dma']\n")
        average = trade_check.check(trade)["data"]
    with market(), tempfile.TemporaryDirectory() as folder:
        trade = os.path.join(folder, "trade.yml")
        with open(trade, "w", encoding="utf-8") as stream:
            stream.write("symbol: TRENT\ndirection: long\nentry_date: 2025-12-19\nplan: {target: 4300}\n")
        level = trade_check.check(trade)["data"]
    # Four December closes times 2/3 and six January closes average 2811.40.
    check("an average over restated bars can fire", average["reasons"] ==
          ["thesis invalidated: close 2660.27 is below 10-SMA (2811.40) — close below 10 dma"], average)
    check("a stored level is read against the price traded that day", level["reasons"][0].startswith(
        "TARGET reached on 2025-12-24: high 4313.30"), level["reasons"])


# With NSE unreachable and no saved list, TMPV's fall on its demerger is a jump nothing explains,
# so the tests below read what a break does.
def test_backtest_holds_nothing_across_a_break():
    with market(bars={"TMPV": TMPV_EARLIER + YAHOO["TMPV"]}, nse_gap=OUTAGE):
        frame, _ = prices.history_df("TMPV")
    tested = backtest.run_symbol(frame, HOLD, "TMPV", 500000, 1.0)
    check("no trade is entered before the break and exited after it",
          not any(t["entry_date"] < "2025-10-14" <= t["exit_date"] for t in tested["trades"]), tested["trades"])
    check("the position open into it is reported", tested["cut"] == ["2025-10-14"], tested["cut"])
    equity = tested["equity"]
    check("every session is still in the account curve", len(equity) == 54, len(equity))
    check("the break moves no money", approx(equity["2025-10-14"], equity["2025-10-13"], 0.01),
          (equity["2025-10-13"], equity["2025-10-14"]))
    # (655.313965 / 681.149658) * (398.841492 / 392.196625) - 1: the two sides of the break chained.
    check("buy and hold counts no loss at the break",
          backtest.buy_and_hold(frame)["total_return_pct"] == -2.2, backtest.buy_and_hold(frame))


def test_backtest_run_names_the_position_it_cut():
    spec_text = ("name: hold\nentry: {signal: ['Close > 0']}\n"
                 "exit: {stop: recent_swing_low, target: min_rrr, min_rrr: 3, time_stop_sessions: 100}\n"
                 "sizing: {risk_per_trade_pct: 1.0}\n")
    with market(bars={"TMPV": TMPV_EARLIER + YAHOO["TMPV"]}, nse_gap=OUTAGE), \
         tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "hold.yml")
        with open(path, "w", encoding="utf-8") as stream:
            stream.write(spec_text)
        env = backtest.run(path, ["TMPV"], out=os.path.join(folder, "report"))
    check("the break and the cut position are both gaps",
          any(gap.startswith("TMPV: price break on 2025-10-14") for gap in env["gaps"])
          and any(gap.startswith("TMPV: a position open into the 2025-10-14") for gap in env["gaps"]),
          env["gaps"])


def test_rotation_benchmark_counts_no_move_into_a_break():
    spec_text = ("name: rot\ninputs:\n  series: {bm: TMPV}\n"
                 "  ranks: {mom: {score: [{column: roc6, weight: 1}]}}\n"
                 "rotation: {rank: mom, every: 100, top_k: 1, benchmark: bm}\n")
    with market(nse_gap=OUTAGE), tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "rot.yml")
        with open(path, "w", encoding="utf-8") as stream:
            stream.write(spec_text)
        env = backtest.run(path, ["TMPV"], out=os.path.join(folder, "report"))
    bench = env["data"]["summary"].get("benchmark")
    # From the first ranked session, 29 Sep: (655.313965 / 666.967285) * (398.841492 / 392.196625) - 1.
    check("the benchmark does not fall with the demerger",
          bench is not None and bench["total_return_pct"] == -0.1, (bench, env["gaps"]))


def test_rotation_neither_holds_nor_buys_across_a_break():
    def book(since):
        spec = {"name": "rot", "inputs": {"ranks": {"mom": {"score": [{"column": "roc6", "weight": 1}]}}},
                "rotation": {"rank": "mom", "every": 100, "top_k": 1}}
        with market(nse_gap=OUTAGE):
            frame, _ = prices.history_df("TMPV")
        frames = {"TMPV": frame[frame.index >= since]}
        extras, _ = spec_inputs.build(frames, spec, strategy.expressions(spec), 1)
        return rotation.simulate(frames, spec, extras, 500000, 0.00125)

    held, gaps = book("2025-09-19")
    check("a holding is sold at the close before the break",
          [t["exit_date"] for t in held["trades"]] == ["2025-10-13"] and held["open_positions"] == 0,
          held["trades"])
    curve = held["equity"]
    check("the book does not fall with the demerger", curve["2025-10-14"] / curve["2025-10-13"] > 0.998,
          (curve["2025-10-13"], curve["2025-10-14"]))
    check("the sale is named", any("2025-10-14 price break; sold" in gap for gap in gaps), gaps)
    # Ranked for the first time on 13 Oct, so the fill falls on the break.
    unbought, gaps = book("2025-10-03")
    check("nothing is bought on the break session",
          unbought["open_positions"] == 0 and not unbought["trades"], unbought)
    check("the skipped buy is named", any("not bought" in gap for gap in gaps), gaps)


def test_indicators_restart_after_a_break():
    with market(nse_gap=OUTAGE):
        env = technicals.report("TMPV", features=["sma10"])
        frame, _ = prices.history_df("TMPV", fresh=True)
    rows = {row["date"]: row for row in env["data"]["rows"]}
    check("a 10-session average needs 10 sessions after the break",
          rows["2025-10-27"]["sma10"] is None and rows["2025-10-28"]["sma10"] is not None,
          (rows["2025-10-27"]["sma10"], rows["2025-10-28"]["sma10"]))
    check("the bands restart too", rows["2025-11-11"]["bb_mid"] is None and rows["2025-11-12"]["bb_mid"] is not None,
          (rows["2025-11-11"]["bb_mid"], rows["2025-11-12"]["bb_mid"]))
    check("a swing low needs 10 sessions after the break",
          math.isnan(strategy.resolve_stop(frame[:"2025-10-20"], "recent_swing_low")),
          strategy.resolve_stop(frame[:"2025-10-20"], "recent_swing_low"))


def test_an_event_never_borrows_an_older_events_values():
    with market(bars={"TMPV": TMPV_EARLIER + YAHOO["TMPV"]}, nse_gap=OUTAGE):
        frame, _ = prices.history_df("TMPV")
    # Filed after the close, so the reaction sessions are 3 Oct, 14 Oct (the break) and 20 Oct.
    stamps = ["2025-10-01T16:00:00", "2025-10-13T16:00:00", "2025-10-17T16:00:00"]
    events = spec_inputs.event_columns(frame, stamps, "res")
    older = events.loc["2025-10-03"]
    check("the older event has both values", not older.isna().any(), older)
    on_break = events.loc["2025-10-14":"2025-10-17", "res_ret"]
    check("a reaction on the break session has no return", on_break.isna().all(), on_break)
    after = events.loc["2025-10-20"]
    # 399.75 / 396.6 - 1; five sessions after the break, short of a 20-session average.
    check("one soon after the break has its own return and no volume ratio",
          approx(after["res_ret"], 0.794, 0.001) and pd.isna(after["res_volx"]), after)


def test_close_series_and_trade_check_start_at_the_break():
    with market(until="2025-10-20", nse_gap=OUTAGE), tempfile.TemporaryDirectory() as folder:
        closes = prices.close_history("TMPV")
        trade = os.path.join(folder, "trade.yml")
        with open(trade, "w", encoding="utf-8") as stream:
            stream.write("symbol: TMPV\ndirection: long\nthesis_invalidation: ['close below 10 dma']\n")
        verdict = trade_check.check(trade)["data"]
    check("closes start at the break", closes["dates"][0] == "2025-10-14", closes["dates"][:3])
    check("an average over pre-break prices does not fire an exit",
          verdict["verdict"] == "HOLD" and any("not enough bars" in item for item in verdict["manual_review"]),
          verdict)


def test_basket_ignores_a_members_break():
    bars = {**AROUND_DEMERGER, "TMPV": YAHOO["TMPV"]}
    with market(until="2025-10-15", bars=bars, nse_gap=OUTAGE):
        def since(symbol, period):
            frame, gaps = prices.history_df(symbol, period)
            return frame[frame.index >= "2025-10-09"], gaps
        index, _ = basket.build(["TMPV", "IRFC", "CDSL", "SIEMENS"], loader=since)
    change = index["Close"]["2025-10-14"] / index["Close"]["2025-10-13"]
    # Mean of the other three members' adjusted changes: 120.352692/121.299896,
    # 1591.978271/1604.761719, 3092.105469/3062.451172.
    check("the index moves with the other members only", approx(change, 0.997969, 1e-5), change)


if __name__ == "__main__":
    run(globals())
