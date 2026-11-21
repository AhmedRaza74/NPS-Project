#!/usr/bin/env python3
"""Shared topology: 12 hosts and 3 OpenFlow 1.3 switches."""

from mininet.topo import Topo


class NPSTopology(Topo):
    def build(self):
        switches = {}

        for number in range(1, 4):
            switches[number] = self.addSwitch(
                's{}'.format(number),
                dpid='{:016x}'.format(number),
                protocols='OpenFlow13',
                failMode='secure'
            )

        for number in range(1, 13):
            switch_number = (number - 1) // 4 + 1
            switch_port = (number - 1) % 4 + 1

            host = self.addHost(
                'h{}'.format(number),
                ip='10.0.0.{}/24'.format(number),
                mac='00:00:00:00:00:{:02x}'.format(number)
            )

            self.addLink(
                host, switches[switch_number],
                port1=0, port2=switch_port
            )

        self.addLink(switches[1], switches[2], port1=5, port2=5)
        self.addLink(switches[2], switches[3], port1=6, port2=5)


topos = {'nps': NPSTopology}
