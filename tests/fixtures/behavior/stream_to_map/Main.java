import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

public class Main {
    static Map<Integer, Integer> index(List<? extends Integer> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k % 2, v -> v * 10));
    }

    static Map<Integer, Integer> nullOnDuplicate(List<Integer> rows) {
        return rows.stream().collect(Collectors.toMap(k -> 1, v -> v == 2 ? null : v));
    }

    public static void main(String[] args) {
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
