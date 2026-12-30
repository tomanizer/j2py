import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

public class Main {
    static List<Integer> range(List<Integer> xs, boolean strict) {
        return xs.stream().filter(x -> strict ? x > 2 : x > 0)
                .filter(x -> x < 4).collect(Collectors.toList());
    }

    static List<Integer> overflow(List<Integer> xs, boolean strict) {
        return xs.stream().filter(x -> strict ? x + 1 < 0 : x == 0)
                .filter(y -> y > 0).collect(Collectors.toList());
    }

    public static void main(String[] args) {
        System.out.println(overflow(Arrays.asList(2147483647), true));
        System.out.println(overflow(Arrays.asList(0, 2147483647), false));
        List<Integer> xs = Arrays.asList(0, 1, 2, 3, 4);
        System.out.println(range(xs, true));
        System.out.println(range(xs, false));
        System.out.println(xs.stream().filter(x -> x == 1 || x == 2)
                .filter(x -> x > 1).collect(Collectors.toList()));
        Map<Integer, List<Integer>> groups = xs.stream().filter(x -> x == 1 || x == 2)
                .filter(x -> x > 1).collect(Collectors.groupingBy(x -> x));
        Map<Integer, Integer> index = xs.stream().filter(x -> x > 0 ? x < 3 : false)
                .filter(x -> x > 1).collect(Collectors.toMap(k -> k, v -> v));
        System.out.println(groups.size());
        System.out.println(index.size());
    }
}
