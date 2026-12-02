"""19단계 Q26: 샤딩 규칙(도메인 layered/sharding.py). DB 없이 돈다.

실행 (s19_scale 폴더에서): python -W ignore -m unittest test_sharding -v
"""

import random
import unittest

from layered import sharding
from layered.sharding import Row, merge_page


class Placement(unittest.TestCase):
    def test_same_member_same_shard(self):
        table = sharding.even_map(2)
        self.assertEqual({sharding.shard_of(42, table) for _ in range(5)}, {sharding.shard_of(42, table)})

    def test_roughly_even(self):
        table = sharding.even_map(2)
        counts = [0, 0]
        for m in range(1, 10_001):
            counts[sharding.shard_of(m, table)] += 1
        self.assertLess(abs(counts[0] - counts[1]), 1000)

    def test_rebalance_moves_only_needed_buckets(self):
        old = sharding.even_map(2)
        new = sharding.rebalance(old, 3)
        moved = sum(1 for a, b in zip(old, new) if a != b)
        self.assertEqual(sorted(new.count(s) for s in range(3)), [21, 21, 22])
        self.assertEqual(moved, 21)                       # 새 샤드가 가져갈 칸만 옮긴다
        self.assertTrue(all(b == 2 for a, b in zip(old, new) if a != b))

    def test_modulo_moves_most(self):
        frac = sharding.moved_fraction(range(1, 30_001), lambda i: i % 2, lambda i: i % 3)
        self.assertAlmostEqual(frac, 2 / 3, places=2)

    def test_bad_sizes(self):
        with self.assertRaises(ValueError):
            sharding.even_map(0)
        with self.assertRaises(ValueError):
            sharding.rebalance(sharding.even_map(3), 2)


class Ids(unittest.TestCase):
    def test_global_ids_never_clash_and_encode_shard(self):
        ids = {sharding.global_id(s, n) for s in range(4) for n in range(1, 1000)}
        self.assertEqual(len(ids), 4 * 999)
        self.assertEqual(sharding.shard_of_id(sharding.global_id(3, 77)), 3)

    def test_range(self):
        for bad in ((-1, 1), (64, 1), (0, 0)):
            with self.assertRaises(ValueError):
                sharding.global_id(*bad)


class Merge(unittest.TestCase):
    def test_paging_matches_single_list(self):
        rnd = random.Random(5)
        rows = [((rnd.randint(0, 50), i), i) for i in range(300)]
        shards = [sorted([r for r in rows if r[1] % 3 == s]) for s in range(3)]
        ref = sorted(rows)
        cursor, got = None, []
        while True:
            per = [[Row(k, v) for k, v in sh if cursor is None or k > cursor][:11] for sh in shards]
            page, cursor = merge_page(per, 10)
            got += [(r.key, r.value) for r in page]
            if cursor is None:
                break
        self.assertEqual(got, ref)

    def test_descending(self):
        per = [[Row((5,), "a"), Row((1,), "b")], [Row((4,), "c")]]
        page, cursor = merge_page(per, 2, descending=True)
        self.assertEqual([r.value for r in page], ["a", "c"])
        self.assertEqual(cursor, (4,))

    def test_unsorted_input_rejected(self):
        with self.assertRaises(ValueError):
            merge_page([[Row((2,), 1), Row((1,), 2)]], 5)


if __name__ == "__main__":
    unittest.main()
