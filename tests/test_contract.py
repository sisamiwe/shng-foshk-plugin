"""Contract tests every SmartPlugin has to pass, see tests/plugin_contract"""

from unittest.mock import patch

from plugins.priv_foshk import Foshk
from tests.plugin_contract.base import BasePluginContractTest
from tests.plugin_contract.with_yaml import YamlPluginContractTest


class TestFoshkContract(BasePluginContractTest, YamlPluginContractTest):
    PLUGIN_CLASS = Foshk
    PLUGIN_INIT_PARAMS = {
        'Gateway_IP': '192.0.2.1',
        'Gateway_Port': 45000,
        'Gateway_Poll_Cycle': 20,
        'Ecowitt_Data_Cycle': 0,
    }
    ITEM_ATTR_SETS = [{'foshk_attribute': 'outtemp'}]

    def setUp(self):
        # without a gateway in the network the plugin does not finish its initialisation
        patcher = patch('plugins.priv_foshk.GatewayDriver')
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
