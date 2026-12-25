import logging
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from plugins.priv_foshk.gateway_device import GatewayDevice

NOW = time.mktime((2026, 12, 22, 12, 0, 0, 0, 0, -1))


@pytest.fixture
def device():
    plugin = SimpleNamespace(
        logger=logging.getLogger('test_foshk'),
        gw_config=SimpleNamespace(api_data_cycle=20, lang='de'),
        read_pickle=lambda filename: None,
        shtime=SimpleNamespace(
            current_year=lambda offset: 2026,
            current_month=lambda offset: 12,
            calendar_week=lambda offset: 52,
            current_day=lambda offset: 22,
            now=lambda: SimpleNamespace(hour=12),
        ),
    )
    return GatewayDevice(plugin)


def test_storm_warning_is_raised_and_expires(device):
    device.pressure_last['diff'] = {'1': -2.0}
    with patch('time.time', return_value=NOW):
        assert device.get_storm_warning() is True

    device.pressure_last['diff'] = {'1': 0.0}
    with patch('time.time', return_value=NOW + 3599):
        assert device.get_storm_warning() is True
    with patch('time.time', return_value=NOW + 3600):
        assert device.get_storm_warning() is False


def test_feels_like_uses_wind_chill_for_wind_in_m_per_s(device):
    data = {'outtemp': -5.0, 'windspeed': 5.0, 'outhumid': 80}
    device.add_temp_data(data)
    assert data['feelslike'] == pytest.approx(-11.2, abs=0.1)


def test_heat_index_uses_humidity(device):
    data = {'outtemp': 32.0, 'windspeed': 1.0, 'outhumid': 70}
    device.add_temp_data(data)
    assert data['heatindex'] == pytest.approx(40.4, abs=0.3)


def test_no_heat_index_without_humidity(device):
    data = {'outtemp': 32.0, 'windspeed': 1.0}
    device.add_temp_data(data)
    assert 'heatindex' not in data


@pytest.mark.parametrize(
    'stopped, kept',
    [
        ((2026, 12, 22, 12, 0), {'hour', 'day', 'week', 'month', 'year'}),
        ((2026, 12, 22, 8, 0), {'day', 'week', 'month', 'year'}),
        ((2026, 12, 21, 12, 0), {'week', 'month', 'year'}),
        ((2026, 11, 22, 12, 0), {'year'}),
        ((2025, 12, 22, 12, 0), set()),
    ],
)
def test_sun_time_survives_restart(device, stopped, kept):
    names = ['hour', 'day', 'week', 'month', 'year']
    saved = {name: (1, 600) for name in names} | {'last': (1, 600)}
    stop_time = int(time.mktime((*stopped, 0, 0, 0, -1)))
    device._plugin_instance.read_pickle = lambda filename: {'data': saved, 'stop_time': stop_time}

    with patch('time.time', return_value=NOW):
        sun_time = device._init_sun_time_dict()

    assert {name for name in names if sun_time[name][1] == 600} == kept
    assert all(sun_time[name][1] in (0, 600) for name in names)
    assert sun_time['last'] == (NOW, 600)


def test_battery_warning_stays_while_battery_is_low(device):
    for level, expected in [('OK', False), ('LOW', True), ('LOW', True), ('OK', False)]:
        data = {}
        device.check_battery(data, {'wh31_ch1': level})
        assert data['battery_warning'] is expected


def test_piezo_rain_field_is_found(device):
    data = {'p_rain_year': 12.5}
    device.get_cumulative_rain_field(data)
    assert device.piezo_rain_total_field == 'p_rain_year'


def test_pressure_trend_without_pressure_is_skipped(device):
    device.pressure_3h.extend([[0, 1000.0]] * 600)
    data = {}
    device.add_pressure_trend(data)
    assert data == {}


def test_sun_duration_adds_to_running_periods_and_restarts_ended_ones(device):
    plugin = device._plugin_instance
    plugin.shtime.day_of_year = lambda: 356
    plugin.get_sh = lambda: SimpleNamespace(sun=SimpleNamespace(pos=lambda: (0.0, 0.5)))
    device.sun_time = {
        'hour': (11, 1800),
        'day': (22, 3600),
        'week': (52, 7200),
        'month': (11, 9000),
        'year': (2026, 36000),
        'last': (NOW - 600, 0),
    }

    with patch('time.time', return_value=NOW):
        result = device.calculate_sun_duration({'solarradiation': 1000})

    assert result == (10, 1.2, 2.2, 0.2, 10.2)
    assert device.sun_time == {
        'hour': (12, 600),
        'day': (22, 4200),
        'week': (52, 7800),
        'month': (12, 600),
        'year': (2026, 36600),
        'last': (NOW, 600),
    }


def test_sun_duration_without_sunshine_only_moves_timestamp(device):
    plugin = device._plugin_instance
    plugin.shtime.day_of_year = lambda: 356
    plugin.get_sh = lambda: SimpleNamespace(sun=SimpleNamespace(pos=lambda: (0.0, 0.0)))
    before = dict(device.sun_time)

    with patch('time.time', return_value=NOW):
        assert device.calculate_sun_duration({'solarradiation': 1000}) is None

    assert device.sun_time == before | {'last': (NOW, before['last'][1])}


@pytest.mark.parametrize('age, loaded', [(60, True), (601, False)])
def test_pressure_data_expires(device, age, loaded):
    saved = {'diff': {'1': 0.5}, 'trend': {}}
    stop_time = int(NOW) - age
    device._plugin_instance.read_pickle = lambda filename: {'data': saved, 'stop_time': stop_time}

    with patch('time.time', return_value=NOW):
        assert (device._init_pressure_last() == saved) is loaded
