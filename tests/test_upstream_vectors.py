"""
API responses and their decoded values, taken from the parser tests of the Ecowitt Gateway driver for WeeWX
https://github.com/weewx-contrib/weewx-gw1000, Copyright (C) 2020-2024 Gary Roderick, GNU GPL v3 or later

The values are the ones of the driver, the keys the ones of this plugin.
"""

import logging
from types import SimpleNamespace

import pytest

from plugins.priv_foshk.config import GatewayConfig
from plugins.priv_foshk.gateway_api import ApiParser

VECTORS = [
    (
        'parse_livedata',
        'FFFF27004001014006260827D20927D22A005A4D00652C272E141A00ED223A1B010B233A4C0600000005FFFF00F6FFFFFFFFFFFFFF620000000061FFFFFFFF60FFEC',
        {
            'intemp': 32.0,
            'inhumid': 38,
            'air_pressure_abs': 1019.4,
            'air_pressure_rel': 1019.4,
            'pm251': 9.0,
            'pm25_24h_avg1': 10.1,
            'soilmoist01': 39,
            'soilmoist02': 20,
            'temp01': 23.7,
            'humid1': 58,
            'temp02': 26.7,
            'humid2': 58,
            'lightningcount': 0,
            'lightningdettime': None,
            'lightningdist': None,
        },
    ),
    (
        'parse_read_rain',
        'FFFF570037800006830000004B840000005285000000BB86000000BB81004B87000A01F4006400E601CC01EA014A00DE006E001488090106FC',
        {
            'p_rain_rate': 0.6,
            'p_rain_day': 7.5,
            'p_rain_week': 8.2,
            'p_rain_month': 18.7,
            'p_rain_year': 18.7,
            'p_rain_event': 7.5,
            'p_rain_gain0': 0.1,
            'p_rain_gain1': 5.0,
            'p_rain_gain2': 1.0,
            'p_rain_gain3': 2.3,
            'p_rain_gain4': 4.6,
            'p_rain_gain5': 4.9,
            'p_rain_gain6': 3.3,
            'p_rain_gain7': 2.22,
            'p_rain_gain8': 1.1,
            'p_rain_gain9': 0.2,
            'rain_reset_day': 9,
            'rain_reset_week': 'Monday',
            'rain_reset_year': 7,
        },
    ),
    (
        'parse_read_rain',
        'FFFF5700540E00001000000000110000000012000000001300000C110D00000F00648000008300000000840000000085000000008600000C728100008700640064006400640064006400640064006400648800000024',
        {
            'rain_rate': 0.0,
            'rain_day': 0.0,
            'rain_week': 0.0,
            'rain_month': 0.0,
            'rain_year': 308.9,
            'rain_event': 0.0,
            'rain_gain': 1.0,
            'p_rain_rate': 0.0,
            'p_rain_day': 0.0,
            'p_rain_week': 0.0,
            'p_rain_month': 0.0,
            'p_rain_year': 318.6,
            'p_rain_event': 0.0,
            'p_rain_gain0': 1.0,
            'p_rain_gain1': 1.0,
            'p_rain_gain2': 1.0,
            'p_rain_gain3': 1.0,
            'p_rain_gain4': 1.0,
            'p_rain_gain5': 1.0,
            'p_rain_gain6': 1.0,
            'p_rain_gain7': 1.0,
            'p_rain_gain8': 1.0,
            'p_rain_gain9': 1.0,
            'rain_reset_day': 0,
            'rain_reset_week': 'Sunday',
            'rain_reset_year': 1,
        },
    ),
    (
        'parse_read_raindata',
        'FFFF34170000000000000034000000340000017B000009255D',
        {'rain_rate': 0.0, 'rain_day': 5.2, 'rain_week': 5.2, 'rain_month': 37.9, 'rain_year': 234.1},
    ),
    (
        'parse_get_mulch_offset',
        'FFFF2C1B00021501FBE5020A6403001A04060005F69C06051407FBC452',
        {
            0: {'humid': 2, 'temp': 2.1},
            1: {'humid': -5, 'temp': -2.7},
            2: {'humid': 10, 'temp': 10.0},
            3: {'humid': 0, 'temp': 2.6},
            4: {'humid': 6, 'temp': 0.0},
            5: {'humid': -10, 'temp': -10.0},
            6: {'humid': 5, 'temp': 2.0},
            7: {'humid': -5, 'temp': -6.0},
        },
    ),
    ('parse_get_pm25_offset', 'FFFF2E0F0000C801FF3802000003FFC708', {0: 20.0, 1: -20.0, 2: 0.0, 3: -5.7}),
    ('parse_get_co2_offset', 'FFFF53091DC7007BFFCB5C', {'co2': 7623, 'pm25': 12.3, 'pm10': -5.3}),
    (
        'parse_read_gain',
        'FFFF360F04F30035000A01F401AE006438',
        {'uv': 0.53, 'solarradiation': 0.1, 'wind': 5.0, 'rain': 4.3},
    ),
    (
        'parse_read_calibration',
        'FFFF3813FFC604FFFFFFE50000003100600900B444',
        {
            'intemp': -5.8,
            'inhumid': 4,
            'air_pressure_abs': -2.7,
            'air_pressure_rel': 4.9,
            'outtemp': 9.6,
            'outhumid': 9,
            'winddir': 180,
        },
    ),
    (
        'parse_get_soilhumiad',
        'FFFF2813002900EB01C803E801350117012300C83D',
        {
            0: {'humidity': 41, 'ad': 235, 'ad_select': 1, 'adj_min': 200, 'adj_max': 1000},
            1: {'humidity': 53, 'ad': 279, 'ad_select': 1, 'adj_min': 35, 'adj_max': 200},
        },
    ),
    ('parse_read_ecowitt', 'FFFF1E040323', {'interval': 3}),
    (
        'parse_read_wunderground',
        'FFFF2016086162636465666768083132333435363738010F',
        {'id': 'abcdefgh', 'password': '12345678'},
    ),
    (
        'parse_read_wow',
        'FFFF221E07776F77313233340871617A787377656408000000000000000001F6',
        {'id': 'wow1234', 'password': 'qazxswed', 'station_num': '\x00\x00\x00\x00\x00\x00\x00\x00'},
    ),
    (
        'parse_read_weathercloud',
        'FFFF241608717765727479756908616263646566676801F9',
        {'id': 'qwertyui', 'key': 'abcdefgh'},
    ),
    (
        'parse_read_customized',
        'FFFF2A27063132333435360861626364656667680D3139322E3136382E322E3232301F4000140001C4',
        {
            'id': '123456',
            'password': 'abcdefgh',
            'server': '192.168.2.220',
            'port': 8000,
            'interval': 20,
            'type': 0,
            'active': 1,
        },
    ),
    (
        'parse_read_usr_path',
        'FFFF5112052F70617468082F6D792F706174683D',
        {'ecowitt_path': '/path', 'wu_path': '/my/path'},
    ),
    ('parse_read_station_mac', 'FFFF2609E868E7129DD7EC', 'E8:68:E7:12:9D:D7'),
    ('parse_read_firmware_version', 'FFFF50120E475732303030435F56322E312E34BB', 'GW2000C_V2.1.4'),
]


@pytest.mark.parametrize('method, response, expected', VECTORS, ids=[vector[0] for vector in VECTORS])
def test_response_is_decoded(method, response, expected):
    parser = ApiParser(SimpleNamespace(logger=logging.getLogger('test_foshk'), gw_config=GatewayConfig()))

    assert getattr(parser, method)(bytes.fromhex(response)) == expected
