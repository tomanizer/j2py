import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

public class Main {
    static String pick(int value) { return "int"; }
    static String pick(long value) { return "long"; }

    static Map<Integer, String> checked(List<Integer> rows) {
        return rows.stream().collect(Collectors.toMap(Math::incrementExact, Main::pick));
    }

    static Map<String, Long> wide(List<Long> rows) {
        return rows.stream().collect(Collectors.toMap(Main::pick, Math::incrementExact));
    }

    public static Map<Integer, Integer> codes(List<Character> rows) {
        return rows.stream().collect(Collectors.toMap(Math::abs, Math::incrementExact));
    }

    Integer keep(Integer row) {
        return row;
    }

    static Map<Integer, Integer> references(List<Integer> rows, Main f) {
        return rows.stream().collect(Collectors.toMap(f::keep, Integer::valueOf));
    }

    int number(int row) { return row; }
    String choose(int row) { return "int"; }
    String choose(long row) { return "long"; }

    static Map<Character, Integer> chars(List<Character> rows, Main f) {
        return rows.stream().collect(Collectors.<Character, Character, Integer>toMap(k -> k, f::number));
    }

    Map<Integer, String> choices(List<Integer> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k, this::choose));
    }

    static Map<Integer, Integer> index(List<? extends Integer> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k % 2, v -> v * 10));
    }

    static Map<Integer, Integer> magnitudes(List<Integer> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k, v -> Math.abs(v)));
    }

    static Map<Integer, Boolean> overflowed(List<Integer> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k, v -> Math.abs(v) < 0));
    }

    static Map<Boolean, String> flags(List<Boolean> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k, String::valueOf));
    }

    static Map<Character, Integer> forwarded(List<Character> rows, Main f) {
        return rows.stream().collect(Collectors.toMap(k -> k, v -> f.number(v)));
    }

    static Map<Integer, Integer> nullOnDuplicate(List<Integer> rows) {
        return rows.stream().collect(Collectors.toMap(k -> 1, v -> v == 2 ? null : v));
    }

    static List<Map<Integer, Integer>> nested(List<Integer> xs, List<Integer> ys) {
        return xs.stream().map(x -> ys.stream()
                .filter(y -> y > x)
                .collect(Collectors.toMap(k -> k, v -> x + v)))
                .collect(Collectors.toList());
    }

    static Map<Integer, String> characterArrays(List<char[]> rows) {
        return rows.stream().collect(Collectors.toMap(k -> 1, String::valueOf));
    }

    static Map<Integer, String> asObjects(List<char[]> rows) {
        return rows.stream().collect(Collectors.toMap(k -> 1, (Object v) -> String.valueOf(v)));
    }

    static List<Integer> increment(List<Integer> rows) {
        return rows.stream().map((Integer n) -> n + 1).collect(Collectors.toList());
    }

    static List<Integer> mappedRound(List<Long> rows) {
        return rows.stream().map(v -> Math.round(v)).collect(Collectors.toList());
    }

    static Map<Long, Integer> nearest(List<Long> rows) {
        return rows.stream().collect(Collectors.<Long, Long, Integer>toMap(k -> k, Math::round));
    }

    static Map<Long, Double> floors(List<Long> rows) {
        return rows.stream().collect(Collectors.<Long, Long, Double>toMap(k -> k, Math::floor));
    }

    static Map<Long, Boolean> sameFloor(List<Long> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k,
                v -> Math.floor(v) == 9007199254740993L));
    }

    static boolean roundedFloat(float n) { return n == 4611686568183201792d; }
    static boolean roundedDouble(double n) { return n == 9007199254740992d; }

    static Map<Boolean, Boolean> precision(List<Long> rows) {
        return rows.stream().collect(Collectors.<Long, Boolean, Boolean>toMap(
                Main::roundedFloat, v -> Main.roundedDouble(v)));
    }

    static boolean sameFloat(float n) { return n == 16777217; }
    static boolean sameDouble(double n) { return 9007199254740993L == n; }

    static boolean minusOne(float n) { return n == 0xffffffff; }

    static Map<Long, Boolean> signed(List<Long> rows) {
        return rows.stream().collect(Collectors.<Long, Long, Boolean>toMap(k -> k, Main::minusOne));
    }

    static Map<Boolean, Boolean> promoted(List<Long> rows) {
        return rows.stream().collect(Collectors.<Long, Boolean, Boolean>toMap(
                Main::sameFloat, v -> Main.sameDouble(v)));
    }

    static int visits = 0;

    Main() { Main.visits = Main.visits + 1; }

    static Map<Integer, String> observed(List<Integer> rows) {
        return rows.stream().filter(x -> x > 0)
                .collect(Collectors.toMap(k -> k, v -> new Main().pick(v)));
    }

    public static void main(String[] args) {
        Map<Long, Integer> integral = nearest(Arrays.asList(16777217L, Long.MAX_VALUE, Long.MIN_VALUE));
        System.out.println(integral.get(16777217L));
        System.out.println(mappedRound(Arrays.asList(16777217L)).get(0));
        System.out.println(integral.get(Long.MAX_VALUE));
        System.out.println(integral.get(Long.MIN_VALUE));
        System.out.println(floors(Arrays.asList(17L)).get(17L));
        System.out.println(sameFloor(Arrays.asList(9007199254740993L)).get(9007199254740993L)
                ? "same floor" : "wrong comparison");
        Map<Boolean, Boolean> rounded = precision(Arrays.asList(9007199254740993L, 4611686293305294849L));
        System.out.println(rounded.get(false) ? "double rounded" : "wrong double");
        System.out.println(rounded.get(true) ? "wrong float" : "float rounded");
        Map<Boolean, Boolean> sides = promoted(Arrays.asList(16777217L, 9007199254740993L));
        System.out.println(sides.get(true) ? "wrong double" : "double promoted");
        System.out.println(sides.get(false) ? "float promoted" : "wrong float");
        Map<Long, Boolean> keys = signed(Arrays.asList(-1L, 4294967296L));
        System.out.println(keys.get(-1L) ? "minus one" : "unsigned");
        System.out.println(keys.get(4294967296L) ? "wrong key" : "distinct");
        System.out.println(observed(Arrays.asList(0, -1)).size());
        System.out.println(Main.visits);
        System.out.println(observed(Arrays.asList(1, -1, 2)).get(2));
        System.out.println(Main.visits);
        System.out.println(characterArrays(Arrays.asList(new char[] {'o', 'k'})).get(1));
        System.out.println(asObjects(Arrays.asList((char[]) null)).get(1));
        System.out.println(increment(Arrays.asList(Integer.MAX_VALUE)).get(0));
        try {
            characterArrays(Arrays.asList(new char[] {'a'}, null));
        } catch (NullPointerException missing) {
            System.out.println("null in String.valueOf(char[])");
        }
        try {
            references(Arrays.asList(), null);
        } catch (NullPointerException missing) {
            System.out.println("null receiver on empty input");
        }
        try {
            references(Arrays.asList(1, null), new Main());
        } catch (NullPointerException missing) {
            System.out.println("null in Integer.valueOf");
        }
        System.out.println(references(Arrays.asList(5), new Main()).get(5));
        Main bound = new Main();
        System.out.println(chars(Arrays.asList('a'), bound).get('a'));
        System.out.println(forwarded(Arrays.asList('a'), bound).get('a'));
        System.out.println(magnitudes(Arrays.asList(-2147483648)).get(-2147483648));
        Map<Integer, Boolean> checks = overflowed(Arrays.asList(-2147483648, -2));
        System.out.println(checks.get(-2147483648) ? "minimum" : "ordinary");
        System.out.println(checks.get(-2) ? "minimum" : "ordinary");
        Map<Boolean, String> names = flags(Arrays.asList(true, false, null));
        System.out.println(names.get(true));
        System.out.println(names.get(false));
        System.out.println(names.get(null));
        System.out.println(bound.choices(Arrays.asList(2)).get(2));
        try {
            bound.choices(Arrays.asList(2, null));
        } catch (NullPointerException missing) {
            System.out.println("null in bound primitive");
        }
        Map<Integer, Integer> units = codes(Arrays.asList('a', (char) 0, (char) 55296, (char) 65535));
        System.out.println(units.get(97));
        System.out.println(units.get(0));
        System.out.println(units.get(55296));
        System.out.println(units.get(65535));
        System.out.println(checked(Arrays.asList(1)).get(2));
        System.out.println(wide(Arrays.asList(2147483647L)).get("long"));
        try {
            checked(Arrays.asList(2147483647));
        } catch (ArithmeticException overflow) {
            System.out.println("overflow");
        }
        try {
            checked(Arrays.asList(1, null));
        } catch (NullPointerException missing) {
            System.out.println("null in Math");
        }
        try {
            wide(Arrays.asList(1L, null));
        } catch (NullPointerException missing) {
            System.out.println("null in overloaded call");
        }
        List<Map<Integer, Integer>> maps = nested(Arrays.asList(-1, 1, -2147483648), Arrays.asList(-1, 1, 2));
        System.out.println(maps.get(0).size());
        System.out.println(maps.get(0).get(2));
        System.out.println(maps.get(2).get(-1));
        Map<Integer, Integer> values = index(Arrays.asList(1, 2));
        System.out.println(values.get(1));
        System.out.println(values.get(0));
        System.out.println(index(Arrays.asList(-1, 2147483646)).get(-1));
        System.out.println(index(Arrays.asList(2147483647)).get(1));
        try {
            index(Arrays.asList(1, 3));
        } catch (IllegalStateException duplicate) {
            System.out.println("duplicate");
        }
        try {
            nullOnDuplicate(Arrays.asList(1, 2));
        } catch (NullPointerException missing) {
            System.out.println("null before duplicate");
        }
    }
}
