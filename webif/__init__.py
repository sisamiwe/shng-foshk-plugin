#!/usr/bin/env python3
# vim: set encoding=utf-8 tabstop=4 softtabstop=4 shiftwidth=4 expandtab
#########################################################################
#  Copyright 2022-     Michael Wenzel               wenzel_michael@web.de
#########################################################################
#  This file is part of SmartHomeNG.
#  https://www.smarthomeNG.de
#  https://knx-user-forum.de/forum/supportforen/smarthome-py
#
#  Web interface of the plugin for Foshk / Ecowitt Weather Gateways.
#
#  SmartHomeNG is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  SmartHomeNG is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with SmartHomeNG. If not, see <http://www.gnu.org/licenses/>.
#
#########################################################################

import hmac
import json
import secrets

import cherrypy

from lib.model.smartplugin import SmartPluginWebIf

from ..exceptions import GatewayIOError

# messages shown after a command, only these can be selected by the url
MESSAGES = {
    ('reboot', 'SUCCESS'): 'Neustart des Gateways wurde ausgelöst.',
    ('reboot', 'FAIL'): 'Neustart des Gateways ist fehlgeschlagen.',
    ('reset', 'SUCCESS'): 'Reset des Gateways wurde ausgelöst.',
    ('reset', 'FAIL'): 'Reset des Gateways ist fehlgeschlagen.',
    ('check_firmware', 'available'): 'Eine neue Firmware ist verfügbar.',
    ('check_firmware', 'current'): 'Die Firmware ist aktuell.',
    ('check_firmware', 'FAIL'): 'Die Firmware konnte nicht geprüft werden.',
}


class WebInterface(SmartPluginWebIf):
    def __init__(self, webif_dir, plugin):
        """
        Initialization of instance of class WebInterface

        :param webif_dir: directory where the webinterface of the plugin resides
        :param plugin: instance of the plugin
        :type webif_dir: str
        :type plugin: object
        """
        self.logger = plugin.logger
        self.webif_dir = webif_dir
        self.plugin = plugin

        # the page shows data received from the network, so it has to be escaped
        self.tplenv = self.init_template_environment(autoescape_templates=('index.html',))
        self._csrf_token = secrets.token_urlsafe(16)

    @cherrypy.expose
    def index(self, reload=None, action=None, result=None):
        """
        Build index.html for cherrypy

        :param action: command which was executed before
        :param result: result of that command
        :return: contents of the template after being rendered
        """
        items = sorted(self.plugin.get_item_list(), key=lambda item: item.property.path.lower())
        tmpl = self.tplenv.get_template('index.html')
        gateway = self.plugin.gateway  # None until the gateway answered for the first time

        return tmpl.render(
            p=self.plugin,
            webif_pagelength=self.plugin.get_parameter_value('webif_pagelength'),
            items=items,
            item_count=len(items),
            data=self.plugin.get_data_snapshot(),
            sources=self._sources(),
            sensors=gateway.api.sensors.get_connected_addresses() if gateway else [],
            sections=self._gateway_sections(),
            maintenance=self._maintenance_rows() if gateway and self.plugin.log_level <= 20 else None,
            message=MESSAGES.get((action, result)),
            csrf_token=self._csrf_token,
        )

    @cherrypy.expose
    def get_data_html(self, dataSet=None):
        """
        Return data to update the webpage

        :param dataSet: Dataset for which the data should be returned
        :return: json string with the values of the items and the received data
        """
        if dataSet not in (None, 'live'):
            return json.dumps({})

        items = {}
        for item in self.plugin.get_item_list():
            value = item()
            items[item.property.path] = {
                # as shown by the page, json would turn True into 'true'
                'value': str(value) if isinstance(value, bool) else value,
                'last_update': item.property.last_update.strftime('%d.%m.%Y %H:%M:%S'),
                'last_change': item.property.last_change.strftime('%d.%m.%Y %H:%M:%S'),
            }
        return json.dumps({'items': items, 'data': self.plugin.get_data_snapshot()}, default=str)

    @cherrypy.expose
    def command(self, action='', csrf=''):
        """
        Execute a gateway command, requested by one of the buttons of the page

        :param action: 'reboot', 'reset' or 'check_firmware'
        :param csrf: token of the page the request comes from
        """
        self._check_post(csrf)
        commands = {
            'reboot': self.plugin.reboot,
            'reset': self.plugin.reset,
            'check_firmware': self.plugin.is_firmware_update_available,
        }
        if action not in commands:
            raise cherrypy.HTTPError(400, 'unknown command')

        try:
            result = commands[action]()
        except Exception as e:
            self.logger.error(f'Command {action} requested via web interface failed: {e}')
            result = 'FAIL'
        else:
            if action == 'check_firmware':
                result = {True: 'available', False: 'current'}.get(result, 'FAIL')
        self.logger.info(f'Command {action} requested via web interface: {result}')

        # redirect, so reloading the page does not repeat the command
        raise cherrypy.HTTPRedirect(f'index?action={action}&result={result}', 303)

    def _check_post(self, csrf: str) -> None:
        """Reject requests which do not come from a form of this page"""
        if cherrypy.request.method != 'POST':
            raise cherrypy.HTTPError(405)
        if not hmac.compare_digest(str(csrf).encode(), self._csrf_token.encode()):
            raise cherrypy.HTTPError(403, 'invalid form token')

    def _sources(self) -> list:
        """Return the data sources in use"""
        gateway = self.plugin.gateway
        if gateway is None:
            return ['api']
        return ['api'] + [source for source, active in (('post', gateway.tcp), ('http', gateway.http)) if active]

    def _gateway_sections(self) -> list:
        """
        Read the settings of the gateway

        :return: list of dicts with title, rows of (name, value) and error
        """
        gateway = self.plugin.gateway
        if gateway is None:
            error = self.translate('Das Gateway hat noch nicht geantwortet.')
            return [{'title': 'Gateway', 'rows': [], 'error': error}]
        api = gateway.api

        def details():
            return [
                ('Model', gateway.gateway_model),
                ('MAC', gateway.mac_address),
                ('IP', gateway.ip_address),
                ('Port', gateway.port),
                ('Firmware', gateway.firmware_version),
            ]

        def discovered():
            return [
                (f'{number}: {key}', device.get(key))
                for number, device in enumerate(getattr(api, 'device_list', []), 1)
                for key in ('model', 'mac', 'ip_address', 'ssid')
            ]

        def custom_server():
            params = dict(api.get_custom_params())
            if params.get('password'):
                params['password'] = '********'
            return list(params.items())

        def per_channel(values: dict) -> list:
            return [
                (f'{channel + 1}: {key}', value) for channel, entry in values.items() for key, value in entry.items()
            ]

        readers = [
            ('Gateway', details),
            ('Gefundene Gateways', discovered),
            ('Systemparameter', lambda: list(api.get_system_params().items())),
            ('Eigener Server', custom_server),
            ('Kalibrierung', lambda: list(api.get_calibration_coefficient().items())),
            ('Kalibrierung Offsets', lambda: list(api.get_offset_calibration().items())),
            ('Kalibrierung Mehrkanal-Sensoren', lambda: per_channel(api.get_mulch_offset())),
            ('Kalibrierung Bodenfeuchte', lambda: per_channel(api.get_soil_calibration())),
            ('Kalibrierung PM2.5', lambda: [(ch + 1, value) for ch, value in api.get_pm25_offset().items()]),
            ('Kalibrierung CO2', lambda: list(api.get_co2_offset().items())),
        ]

        sections = []
        for title, reader in readers:
            try:
                sections.append({'title': title, 'rows': reader(), 'error': None})
            except GatewayIOError as e:
                # every further request would run into the same timeouts
                sections.append({'title': title, 'rows': [], 'error': str(e)})
                break
            except Exception as e:
                self.logger.debug(f'Reading "{title}" for the web interface failed: {e!r}')
                sections.append({'title': title, 'rows': [], 'error': str(e)})
        return sections

    def _maintenance_rows(self) -> list:
        """Return internal values of the plugin, shown at log level INFO and below"""
        gateway = self.plugin.gateway
        sensors = gateway.api.sensors
        return [
            ('last_lightning', gateway.last_lightning),
            ('last_rain', gateway.last_rain),
            ('rain_total_field', gateway.rain_total_field),
            ('piezo_rain_total_field', gateway.piezo_rain_total_field),
            ('sensors_missed', gateway.sensors_missed),
            ('wind_avg10m', list(gateway.wind_avg10m)),
            ('battery_and_signal_data', sensors.get_battery_and_signal_data()),
            ('battery_description_data', sensors.get_battery_description_data()),
        ]
