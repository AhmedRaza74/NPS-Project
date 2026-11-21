"""Small boundary doubles; these tests do not emulate Ryu or Open vSwitch."""

import logging
from types import ModuleType, SimpleNamespace


class RyuApp:
    def __init__(self, *args, **kwargs):
        self.logger = logging.getLogger(type(self).__name__)

    def close(self):
        pass


def ryu_modules():
    names = (
        'ryu', 'ryu.base', 'ryu.base.app_manager', 'ryu.controller',
        'ryu.controller.ofp_event', 'ryu.controller.handler', 'ryu.ofproto',
        'ryu.ofproto.ofproto_v1_3', 'ryu.lib', 'ryu.lib.packet',
        'ryu.lib.packet.packet', 'ryu.lib.packet.ethernet',
        'ryu.lib.packet.ether_types', 'ryu.lib.hub',
    )
    modules = {name: ModuleType(name) for name in names}
    for name, module in modules.items():
        module.__path__ = []
        parent, _, child = name.rpartition('.')
        if parent:
            setattr(modules[parent], child, module)
    modules['ryu.base.app_manager'].RyuApp = RyuApp
    for name in ('EventOFPSwitchFeatures', 'EventOFPPacketIn',
                 'EventOFPErrorMsg', 'EventOFPStateChange'):
        setattr(modules['ryu.controller.ofp_event'], name, type(name, (), {}))
    handler = modules['ryu.controller.handler']
    handler.CONFIG_DISPATCHER = 'config'
    handler.MAIN_DISPATCHER = 'main'
    handler.DEAD_DISPATCHER = 'dead'
    handler.set_ev_cls = lambda *args: lambda function: function
    modules['ryu.ofproto.ofproto_v1_3'].OFP_VERSION = 4
    hub = modules['ryu.lib.hub']
    hub.spawn = lambda function: None
    hub.kill = lambda thread: None
    return modules


def datapath(switch_id):
    messages = []
    parser = SimpleNamespace(
        OFPMatch=lambda **fields: fields,
        OFPActionOutput=lambda port: SimpleNamespace(port=port),
        OFPInstructionActions=lambda kind, actions: SimpleNamespace(
            type=kind, actions=actions),
        OFPFlowMod=lambda **fields: SimpleNamespace(**{
            'command': 0, 'cookie': 0, 'instructions': [], **fields}),
    )
    protocol = SimpleNamespace(
        OFPIT_APPLY_ACTIONS=4, OFPP_FLOOD=0xfffffffb,
        OFPP_ANY=0xffffffff, OFPG_ANY=0xffffffff,
        OFPFC_ADD=0, OFPFC_DELETE_STRICT=4,
    )
    return SimpleNamespace(
        id=switch_id, ofproto=protocol, ofproto_parser=parser,
        messages=messages, send_msg=messages.append,
    )
