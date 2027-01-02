import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

public class Main {
    static class Key {
        final int id;

        Key(int id) {
            this.id = id;
        }

        @Override
        public boolean equals(Object o) {
            if (this == o) {
                return true;
            }
            if (!(o instanceof Key)) {
                return false;
            }
            Key other = (Key) o;
            return other.id == id;
        }

        @Override
        public int hashCode() {
            return id;
        }
    }

    static class Wide extends Key {
        final int width;

        Wide(int id, int width) {
            super(id);
            this.width = width;
        }

        @Override
        public boolean equals(Object o) {
            return super.equals(o) && o instanceof Wide && ((Wide) o).width == width;
        }

        @Override
        public int hashCode() {
            return super.hashCode() * 31 + width;
        }
    }

    static class Plain {
        @Override
        public boolean equals(Object o) {
            return super.equals(o);
        }
    }

    static int bit(boolean value) {
        return value ? 1 : 0;
    }

    static <T> int same(T left, T right) {
        return bit(left == right);
    }

    static class Name {
        final int id;

        Name(int id) {
            this.id = id;
        }

        @Override
        public boolean equals(Object o) {
            return this == o;
        }

        public boolean equals(Name o) {
            return true;
        }

        @Override
        public int hashCode() {
            return 1;
        }
    }

    static boolean pick(String text, boolean flag) {
        return text.equals(flag ? "x" : "y");
    }

    static class Holder {
        final Key held = new Key(5);

        Key getHeld() {
            return held;
        }
    }

    static class SubHolder extends Holder {
    }

    static class SubName extends Name {
        SubName() {
            super(9);
        }

        public boolean equals(SubName o) {
            return true;
        }
    }

    static class Code {
        @Override
        public boolean equals(Object o) {
            return this == o;
        }

        public boolean equals(String o) {
            return true;
        }

        @Override
        public int hashCode() {
            return 3;
        }
    }

    public static void main(String[] args) {
        List<SubName> subs = new ArrayList<>();
        subs.add(new SubName());
        Object text = "x";
        System.out.println(bit(subs.contains(new SubName())) + " " + bit(new Code().equals(text))
                + " " + bit(new Code().equals("x")));
        SubHolder first = new SubHolder();
        SubHolder second = new SubHolder();
        System.out.println(bit(first.getHeld() == second.getHeld()) + " " + bit(first.held != second.held)
                + " " + bit(first.getHeld() == first.getHeld()));
        Object hidden = new Name(2);
        System.out.println(bit(new Name(1).equals(hidden)) + " " + bit(new Name(1).equals(new Name(2))));
        List<Name> people = new ArrayList<>();
        people.add(new Name(1));
        System.out.println(bit(people.contains(new Name(1))));
        System.out.println(bit(pick("z", false)) + " " + bit(pick("y", false)) + " " + bit(pick("x", true)));
        Key one = new Key(1);
        Key copy = new Key(1);
        Wide wide = new Wide(1, 2);
        System.out.println(bit(one.equals(copy)) + " " + bit(one == copy) + " " + bit(one != copy));
        System.out.println(bit(one.equals(wide)) + " " + bit(wide.equals(one)));
        System.out.println(bit(wide.equals(new Wide(1, 2))) + " " + bit(wide.equals(new Wide(1, 3))));
        System.out.println(bit(Objects.equals(one, copy)) + " " + bit(Objects.equals(null, copy)));
        System.out.println(same(one, copy) + " " + same(one, one) + " " + same("a", "a"));
        System.out.println(bit(new Plain().equals(new Plain())));

        List<Key> list = new ArrayList<>();
        list.add(one);
        System.out.println(bit(list.contains(copy)) + " " + bit(list.contains(new Key(2))));
        Set<Key> set = new HashSet<>();
        set.add(one);
        set.add(copy);
        set.add(wide);
        System.out.println(set.size() + " " + bit(set.contains(new Wide(1, 2))));
        Map<Key, String> names = new HashMap<>();
        names.put(one, "first");
        names.put(copy, "second");
        System.out.println(names.size() + " " + names.get(new Key(1)));
    }
}
