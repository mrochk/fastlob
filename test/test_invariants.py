'''Randomized tests: feed random operations to the lob and check its internal invariants after each step, and compare
its behaviour with a deliberately naive reference implementation.'''

import sys
import time
import random
import logging
import threading
import unittest
from decimal import Decimal

from fastlob import Orderbook, OrderParams, OrderSide, OrderType
from fastlob.enums import OrderStatus

BID, ASK = OrderSide.BID, OrderSide.ASK
D = Decimal

class RefBook:
    '''Naive price-time priority book. Entries are [id, qty] lists, fake orders have id None.'''

    def __init__(self):
        self.levels = {BID: {}, ASK: {}} # side -> price -> [[id, qty], ...]
        self.orders = {}                 # id -> dict(side, price, qty, status)

    def best(self, side):
        prices = self.levels[side]
        if not prices: return None
        return max(prices) if side == BID else min(prices)

    def crosses(self, side, price, opp_price):
        return price >= opp_price if side == BID else price <= opp_price

    def matchable(self, side, price):
        opp = OrderSide.invert(side)
        return sum(q for p, es in self.levels[opp].items() if self.crosses(side, price, p) for _, q in es)

    def process(self, oid, side, price, qty, otype):
        opp = OrderSide.invert(side)
        best = self.best(opp)
        is_market = best is not None and self.crosses(side, price, best)

        if otype == OrderType.FOK and (not is_market or self.matchable(side, price) < qty):
            return False, {}

        order = dict(side=side, price=price, qty=qty, status=OrderStatus.CREATED)
        executed = {}

        while is_market and order['qty'] > 0:
            best = self.best(opp)
            if best is None or not self.crosses(side, price, best): break
            queue = self.levels[opp][best]
            entry = queue[0]
            take = min(entry[1], order['qty'])
            executed[best] = executed.get(best, 0) + take
            entry[1] -= take
            order['qty'] -= take
            order['status'] = OrderStatus.PARTIAL
            if entry[0] is not None: self.orders[entry[0]]['qty'] = entry[1]
            if entry[1] == 0:
                queue.pop(0)
                if entry[0] is not None: self.orders[entry[0]]['status'] = OrderStatus.FILLED
                if not queue: del self.levels[opp][best]
            elif entry[0] is not None: self.orders[entry[0]]['status'] = OrderStatus.PARTIAL

        if order['qty'] == 0: order['status'] = OrderStatus.FILLED
        elif order['status'] != OrderStatus.PARTIAL: order['status'] = OrderStatus.PENDING

        self.orders[oid] = order
        if order['qty'] > 0: self.levels[side].setdefault(price, []).append([oid, order['qty']])
        return True, executed

    def _entry(self, oid):
        o = self.orders[oid]
        return next(e for e in self.levels[o['side']][o['price']] if e[0] == oid)

    def _remove(self, oid):
        o = self.orders[oid]
        queue = self.levels[o['side']][o['price']]
        queue.remove(self._entry(oid))
        if not queue: del self.levels[o['side']][o['price']]

    def live(self, oid):
        return oid in self.orders and self.orders[oid]['status'] in (OrderStatus.PENDING, OrderStatus.PARTIAL)

    def cancel(self, oid):
        if not self.live(oid): return False
        self._remove(oid); self.orders[oid]['status'] = OrderStatus.CANCELED
        return True

    def update(self, oid, qty):
        if not self.live(oid): return False
        o = self.orders[oid]
        if qty > o['qty']:
            entry = self._entry(oid); queue = self.levels[o['side']][o['price']]
            queue.remove(entry); queue.append(entry)
        self._entry(oid)[1] = qty; o['qty'] = qty
        return True

    def fake(self, side, price, vol):
        queue = self.levels[side].get(price, [])
        queue[:] = [e for e in queue if e[0] is not None]
        if vol > 0: queue.append([None, vol])
        if queue: self.levels[side][price] = queue
        else: self.levels[side].pop(price, None)

def lob_levels(lob, side):
    '''(price -> [(id|None, qty), ...]) as seen by the lob, best first.'''
    sd = lob._bidside if side == BID else lob._askside
    result = {}
    for lim in sd.limits():
        queue = [(None if o.otype() == OrderType.FAKE else o.id(), o.quantity())
                 for o in lim._orderqueue if o.status() != OrderStatus.CANCELED]
        result[lim.price()] = queue
    return result

class TestInvariants(unittest.TestCase):

    def setUp(self):
        # the random operations trigger many (expected) warnings, e.g. canceling an already filled order
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def check_invariants(self, lob):
        for sd in (lob._bidside, lob._askside):
            total = D(0)
            for lim in sd.limits():
                live = [o for o in lim._orderqueue if o.status() != OrderStatus.CANCELED]
                self.assertTrue(all(o.valid() for o in live))
                self.assertTrue(all(o.quantity() > 0 for o in live))
                self.assertEqual(lim.valid_orders(), len(live))
                self.assertEqual(lim.volume(), sum((o.quantity() for o in live), D(0)))
                self.assertGreater(lim.valid_orders(), 0)
                total += lim.volume()
            self.assertEqual(sd.volume(), total)
        if not lob._bidside.empty() and not lob._askside.empty():
            self.assertLess(lob._bidside.best().price(), lob._askside.best().price())

    def check_against_ref(self, lob, ref):
        for side in (BID, ASK):
            mine = lob_levels(lob, side)
            theirs = {D(p).quantize(D('0.01')): [(i, D(q)) for i, q in es] for p, es in ref.levels[side].items()}
            self.assertEqual(mine, theirs)
        for oid, o in ref.orders.items():
            self.assertEqual(lob.get_status(oid), (o['status'], D(o['qty'])), oid)

    def run_random(self, seed, steps, with_fakes):
        rnd = random.Random(seed)
        ref = RefBook()
        lob = Orderbook.from_snapshot({'bids': [], 'asks': []}, start=True)
        self.addCleanup(lob.stop)
        ids = []

        for step in range(steps):
            op = rnd.random()
            ctx = f'seed={seed} step={step}'

            if op < 0.55:
                side = rnd.choice((BID, ASK))
                price, qty = rnd.randint(95, 105), rnd.randint(1, 6)
                otype = rnd.choice((OrderType.GTC, OrderType.GTC, OrderType.GTC, OrderType.FOK))
                res = lob(OrderParams(side, price, qty, otype))
                ok, executed = ref.process(res.orderid(), side, D(price), D(qty), otype) if res.orderid() else (False, {})
                if not res.orderid(): ok, executed = ref.process('?', side, D(price), D(qty), otype)
                self.assertEqual(res.success(), ok, ctx)
                if ok:
                    ids.append(res.orderid())
                    self.assertEqual({k: v for k, v in (res.execprices() or {}).items()},
                                     {D(k).quantize(D('0.01')): D(v) for k, v in executed.items()}, ctx)
                else:
                    ref.orders.pop('?', None)

            elif op < 0.70 and ids:
                oid = rnd.choice(ids)
                self.assertEqual(lob.cancel(oid).success(), ref.cancel(oid), ctx)

            elif op < 0.85 and ids:
                oid, qty = rnd.choice(ids), rnd.randint(1, 8)
                self.assertEqual(lob.update(oid, qty).success(), ref.update(oid, D(qty)), ctx)

            elif with_fakes:
                side, price, vol = rnd.choice((BID, ASK)), rnd.randint(95, 105), rnd.randint(0, 6)
                key = 'bids' if side == BID else 'asks'
                opp_best = ref.best(OrderSide.invert(side))
                # a data feed never crosses the book, and step_updates does not match orders
                if vol > 0 and opp_best is not None and ref.crosses(side, D(price), opp_best): continue
                lob.step_updates({'bids': [], 'asks': [], key: [(price, vol)]})
                ref.fake(side, D(price), D(vol))

            self.check_invariants(lob)
            self.check_against_ref(lob, ref)

    def test_random_orders(self):
        for seed in range(15): self.run_random(seed, 250, with_fakes=False)

    def test_random_orders_with_fake_orders(self):
        for seed in range(100, 115): self.run_random(seed, 250, with_fakes=True)

    def test_concurrent_use(self):
        '''Many threads hammer the same lob (plus the background GTD cleaner), the book must stay consistent.'''

        # force very frequent thread switches, otherwise races are almost never triggered
        self.addCleanup(sys.setswitchinterval, sys.getswitchinterval())
        sys.setswitchinterval(1e-6)

        lob = Orderbook(start=True)
        self.addCleanup(lob.stop)
        errors = []

        def worker(seed):
            rnd = random.Random(seed)
            mine = []
            try:
                for _ in range(1500):
                    op = rnd.random()
                    if op < 0.6:
                        side, price, qty = rnd.choice((BID, ASK)), rnd.randint(98, 102), rnd.randint(1, 6)
                        otype = rnd.choice((OrderType.GTC, OrderType.GTC, OrderType.FOK, OrderType.GTD))
                        expiry = int(time.time()) + 2 if otype == OrderType.GTD else None
                        res = lob(OrderParams(side, price, qty, otype, expiry))
                        if res.success(): mine.append(res.orderid())
                        if otype == OrderType.FOK and res.success():
                            # a FOK order must either be rejected or entirely filled, never partially
                            filled = sum(res.execprices().values())
                            if filled != qty: errors.append(f'FOK order of {qty} only filled {filled}')
                    elif op < 0.8 and mine: lob.cancel(rnd.choice(mine))
                    elif mine: lob.update(rnd.choice(mine), rnd.randint(1, 8))
            except Exception as e: errors.append(repr(e))

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads: t.start()
        for t in threads: t.join()

        self.assertEqual(errors, [])
        self.check_invariants(lob)

        time.sleep(3.5) # let every GTD order expire, and the cleaner remove them
        self.assertTrue(lob._thread.is_alive())
        self.assertEqual(len(lob._expirymap), 0)
        for oid, order in lob._orders.items():
            if order.otype() == OrderType.GTD: self.assertFalse(order.valid(), oid)
        self.check_invariants(lob)


if __name__ == '__main__': unittest.main()
