public class EqualsHash {
    static class Key {
        int id;

        @Override
        public boolean equals(Object o) {
            return this == o || o instanceof Key && ((Key) o).id == id;
        }

        @Override
        public int hashCode() {
            return id;
        }
    }

    static class Marker {
        @Override
        public boolean equals(Object o) {
            return super.equals(o);
        }
    }

    static boolean equal(Key left, Key right) {
        return left.equals(right);
    }

    static boolean same(Key left, Key right) {
        return left == right;
    }

    static boolean sameItem(Object left, Object right) {
        return left == right;
    }
}
