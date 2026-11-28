import unittest, logging
from decimal import Decimal
from hypothesis import given, strategies as st

from fastlob import Orderbook, OrderSide, OrderParams, OrderType
from fastlob.enums import OrderStatus
from fastlob.utils import todecimal_price, todecimal_quantity
from fastlob.consts import TICK_SIZE_PRICE, TICK_SIZE_QTY, MAX_VALUE

valid_name = st.text(max_size=1000)
valid_qty = st.decimals(min_value=TICK_SIZE_QTY, max_value=MAX_VALUE, places=2)
valid_n_snapshot = st.integers(min_value=1, max_value=100)

class TestSide(unittest.TestCase):
    def setUp(self):
        logging.basicConfig(level=logging.FATAL)

    @given(valid_name)
    def test_init(self, name):
        lob = Orderbook(name)

        self.assertEqual(lob._name, name)

        self.assertEqual(lob.best_ask(), None)
        self.assertEqual(lob.best_bid(), None)
        self.assertEqual(lob.midprice(), None)
        self.assertEqual(lob.spread(), None)

    @given(valid_n_snapshot)
    def test_from_snapshot(self, N):

        range_bids = list(range(1, N+1))
        range_asks = list(range(N+2, 2*N+2))

        snapshot = {
            'bids': [(a, b) for a, b in zip(range_bids, range_bids)],
            'asks': [(a, b) for a, b in zip(range_asks, range_asks)],
        }

        lob = Orderbook.from_snapshot(snapshot)

        self.assertEqual(lob.n_prices(), 2*N)

        for a, b in zip(lob.best_bids(lob.n_bids()), list(reversed(snapshot['bids']))):
            self.assertTupleEqual(a[:2], b)
            price = a[0]
            self.assertTrue(lob._bidside.get_limit(price).fakeorder_exists())
            self.assertEqual(lob._bidside.get_limit(price).valid_orders(), 1)
            self.assertEqual(lob._bidside.get_limit(price).real_orders(), 0)

        for a, b in zip(lob.best_asks(lob.n_asks()), snapshot['asks']):
            self.assertTupleEqual(a[:2], b)
            price = a[0]
            self.assertTrue(lob._askside.get_limit(price).fakeorder_exists())
            self.assertEqual(lob._askside.get_limit(price).valid_orders(), 1)
            self.assertEqual(lob._askside.get_limit(price).real_orders(), 0)

    def test_load_updates_and_step(self):
        lob = Orderbook()
        updates = [
            {"bids": [(100, 10), (99, 0)], "asks": [(101, 5), (102, 0)]},
            {"bids": [(101, 15)], "asks": [(100, 4)]},
        ]

        lob.load_updates(updates)

        # First update
        lob.step()
        self.assertEqual(lob.n_bids(), 1)
        self.assertEqual(lob.n_asks(), 1)
        self.assertEqual(lob.best_bid()[:2], (100, 10))
        self.assertEqual(lob.best_ask()[:2], (101, 5))

        # Second update
        lob.step()
        self.assertEqual(lob.n_bids(), 2)
        self.assertEqual(lob.n_asks(), 2)
        self.assertEqual(lob.best_bid()[:2], (101, 15))
        self.assertEqual(lob.best_ask()[:2], (100, 4))

    def test_step_without_load(self):
        lob = Orderbook()
        lob.step()  # Should be a no-op with no crash
        self.assertIsNone(lob.best_bid())
        self.assertIsNone(lob.best_ask())

    def test_step_after_updates_exhausted(self):
        lob = Orderbook()
        updates = [{"bids": [(99, 1)], "asks": [(101, 2)]}]
        lob.load_updates(updates)

        lob.step()  # Applies update
        self.assertEqual(lob.n_bids(), 1)
        self.assertEqual(lob.n_asks(), 1)

        lob.step()  # No-op, should not throw
        self.assertEqual(lob.n_bids(), 1)
        self.assertEqual(lob.n_asks(), 1)

    @given(valid_qty, valid_qty)
    def test_imbalance1(self, qty_ask, qty_bid):
        lob = Orderbook()
        lob.start()

        lob(OrderParams(OrderSide.ASK, 120, qty_ask))
        lob(OrderParams(OrderSide.BID, 95, qty_bid))

        self.assertEqual(lob.imbalance(), qty_bid / (qty_ask + qty_bid))

        lob.stop()

    @given(valid_qty)
    def test_imbalance2(self, qty):
        lob = Orderbook()
        lob.start()

        N = 1_000

        for i in range(N-10):

            lob(OrderParams(OrderSide.ASK, N+i+1, qty))
            lob(OrderParams(OrderSide.BID, N-i-1, qty))

        self.assertEqual(lob.imbalance(), 0.5)

        lob.stop()

    #@given(valid_qty, valid_qty)
    def test_weighted_midprice(self, qty_ask = 1, qty_bid = 2):
        lob = Orderbook()
        lob.start()

        N = 1_000

        for i in range(N-10):

            lob(OrderParams(OrderSide.ASK, N+i+1, qty_ask))
            lob(OrderParams(OrderSide.BID, N-i-1, qty_bid))

        if qty_bid != qty_ask:
            self.assertNotEqual(lob.midprice(), lob.weighted_midprice())
        else: self.assertEqual(lob.midprice(), lob.weighted_midprice())

        lob.stop()

    def test_context_manager(self):
        with Orderbook() as lob:
            self.assertTrue(lob.is_running())

        with Orderbook(start=True) as lob:
            self.assertTrue(lob.is_running())

        with Orderbook(start=False) as lob:
            self.assertTrue(lob.is_running())

        lob = Orderbook(start=False)
        with lob as l: self.assertTrue(l.is_running())
        self.assertFalse(lob.is_running())

        lob = Orderbook(start=True)
        with lob as l: self.assertTrue(l.is_running())
        self.assertFalse(lob.is_running())

        

    def test_whole_order_fill_marks_filled(self):
        with Orderbook() as lob:
            a1 = lob(OrderParams(OrderSide.ASK, 10, 2)).orderid()
            lob(OrderParams(OrderSide.ASK, 10, 3))

            lob(OrderParams(OrderSide.BID, 10, 2)) # exactly matches a1, limit stays

            self.assertEqual(lob.get_status(a1), (OrderStatus.FILLED, 0))
            self.assertFalse(lob.cancel(a1).success())
            self.assertEqual(lob.asks_volume(), 3)
            self.assertEqual(lob.best_ask()[1:], (3, 1))

    def test_matched_fakeorder_then_deleted(self):
        lob = Orderbook.from_snapshot({'bids': [(9, 1)], 'asks': [(10, 5)]}, start=True)
        lob(OrderParams(OrderSide.ASK, 10, 3)) # real order behind the fake one
        lob(OrderParams(OrderSide.BID, 10, 5)) # eats the fake order

        self.assertEqual(lob.best_ask()[1:], (3, 1))

        lob.step_updates({'bids': [], 'asks': [(10, 0)]}) # stale delete must not touch the real order
        self.assertEqual(lob.best_ask(), (10, 3, 1))
        self.assertEqual(lob.asks_volume(), 3)
        lob.stop()

    def test_execprices_all_result_kinds(self):
        with Orderbook() as lob:
            self.addCleanup(lob.stop)
            A, B = OrderSide.ASK, OrderSide.BID

            limit = lob(OrderParams(B, 10, 1))
            self.assertIsNone(limit.execprices())

            self.assertIsNone(lob.update(limit.orderid(), 2).execprices())
            self.assertIsNone(lob.cancel(limit.orderid()).execprices())
            self.assertIsNone(lob(OrderParams(A, 10, 1, OrderType.FOK)).execprices()) # error

            lob(OrderParams(A, 10, 1))
            market = lob(OrderParams(B, 10, 1))
            self.assertEqual(market.execprices(), {todecimal_price(10): todecimal_quantity(1)})

            lob(OrderParams(A, 10, 1))
            partial = lob(OrderParams(B, 10, 3))
            self.assertEqual(partial.execprices(), {todecimal_price(10): todecimal_quantity(1)})

    def test_empty_book_queries(self):
        with Orderbook() as lob:
            self.assertIsNone(lob.imbalance())
            self.assertIsNone(lob.weighted_midprice())
            self.assertIsNone(lob.midprice())
            self.assertIsNone(lob.spread())

    def test_invalid_n(self):
        with Orderbook() as lob:
            lob(OrderParams(OrderSide.ASK, 11, 1))
            lob(OrderParams(OrderSide.BID, 9, 1))
            self.assertIsNone(lob.imbalance(0))
            self.assertIsNone(lob.weighted_midprice(0))
            self.assertEqual(lob.imbalance(1), todecimal_quantity('0.5'))

    def test_volume_n_is_decimal(self):
        with Orderbook() as lob:
            self.assertIsInstance(lob.bids_volume(1), Decimal)
            self.assertIsInstance(lob.asks_volume(1), Decimal)

    def test_single_cleaner_thread(self):
        lob = Orderbook()
        lob.start(); first = lob._thread
        lob.start() # already running, must not spawn another thread
        self.assertIs(lob._thread, first)
        lob.stop()
        self.assertFalse(first.is_alive())
        lob.start(); second = lob._thread
        self.assertIsNot(first, second)
        lob.stop()
        self.assertFalse(second.is_alive())

    def test_fok_message_names_order_side(self):
        with Orderbook() as lob:
            lob(OrderParams(OrderSide.ASK, 10, 1))
            lob(OrderParams(OrderSide.BID, 9, 1))
            bid = lob(OrderParams(OrderSide.BID, 10, 5, OrderType.FOK))
            ask = lob(OrderParams(OrderSide.ASK, 9, 5, OrderType.FOK))
            self.assertIn('FOK bid', bid.messages()[0])
            self.assertIn('FOK ask', ask.messages()[0])

    def test_update_loses_priority_only_when_increased(self):
        with Orderbook() as lob:
            ids = [lob(OrderParams(OrderSide.ASK, 10, 2)).orderid() for _ in range(3)]

            self.assertTrue(lob.update(ids[0], 1).success()) # decrease, keeps priority
            lob(OrderParams(OrderSide.BID, 10, 1))
            self.assertEqual(lob.get_status(ids[0]), (OrderStatus.FILLED, 0))

            self.assertTrue(lob.update(ids[1], 3).success()) # increase, goes behind ids[2]
            lob(OrderParams(OrderSide.BID, 10, 2))
            self.assertEqual(lob.get_status(ids[2]), (OrderStatus.FILLED, 0))
            self.assertEqual(lob.get_status(ids[1]), (OrderStatus.PENDING, 3))
            self.assertEqual(lob.asks_volume(), 3)

    def test_partially_matched_order_is_partial(self):
        with Orderbook() as lob:
            lob(OrderParams(OrderSide.ASK, 10, 1))
            res = lob(OrderParams(OrderSide.BID, 10, 3)) # 1 matched, 2 placed

            self.assertEqual(lob.get_status(res.orderid()), (OrderStatus.PARTIAL, 2))
            self.assertTrue(any('partially filled by engine' in m for m in res.messages()))
            self.assertEqual(lob.best_bid()[1], 2)

