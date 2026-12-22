import logging
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from ruamel.yaml import YAML

from plugins.priv_foshk import Foshk


@pytest.fixture
def plugin():
    # __init__ needs a gateway in the network, so only the needed attributes are set
    plugin = Foshk.__new__(Foshk)
    plugin.logger = logging.getLogger('test_foshk')
    plugin.alive = False
    plugin.data_dict = {}
    plugin.gateway = MagicMock()
    plugin.gw_config = MagicMock(fw_check_crontab=None)
    plugin._data_lock = threading.RLock()
    plugin._plg_item_dict = {}
    plugin._item_lookup_dict = {}
    plugin._pause_item = None
    plugin._pause_item_path = ''
    plugin.get_parameter_value = lambda name: ''
    plugin.get_fullname = lambda: 'foshk'
    plugin.scheduler_add = MagicMock()
    plugin.scheduler_remove_all = MagicMock()
    return plugin


def test_run_returns_and_can_be_resumed_after_pause(plugin):
    plugin.run()
    assert plugin.alive

    plugin.on_pause_item_change(True)
    assert not plugin.alive

    plugin.on_pause_item_change(False)
    assert plugin.alive


def test_received_data_updates_the_mapped_item(plugin):
    item = MagicMock()
    item.property.path = 'weather.outtemp'
    plugin.add_item(item, config_data_dict={'source': 'api'}, mapping='api.outtemp')
    plugin.alive = True

    plugin.process_data('api', {'outtemp': 5.0})
    plugin.process_data('post', {'outtemp': 7.0})

    item.assert_called_once_with(5.0, 'foshk', 'api')


def test_received_data_is_ignored_while_stopped(plugin):
    plugin.process_data('api', {'outtemp': 5.0})
    assert plugin.data_dict == {}


def test_version_in_metadata_matches_class():
    metadata = YAML(typ='safe').load(Path(__file__).parents[1].joinpath('plugin.yaml').read_text(encoding='utf-8'))
    assert metadata['plugin']['version'] == Foshk.PLUGIN_VERSION


@pytest.mark.parametrize('command', ['reboot', 'reset'])
def test_item_set_to_true_triggers_the_gateway_command_once(plugin, command):
    item = MagicMock(conf={'foshk_attribute': command})
    item.property.path = f'weather.{command}'
    plugin.has_iattr = lambda conf, attr: attr in conf
    plugin.get_iattr_value = lambda conf, attr: conf[attr]
    update_item = plugin.parse_item(item)
    plugin.alive = True

    item.return_value = False
    update_item(item, 'admin')
    getattr(plugin.gateway, command).assert_not_called()

    item.return_value = True
    update_item(item, 'admin')
    getattr(plugin.gateway, command).assert_called_once_with()
    item.assert_called_with(False, 'foshk')
