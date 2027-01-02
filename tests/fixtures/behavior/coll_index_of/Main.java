import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

public class Main {
    static class Key {
        final int id;

        Key(int id) {
            this.id = id;
        }

        @Override
        public boolean equals(Object o) {
            return o instanceof Key && ((Key) o).id == id;
        }

        @Override
        public int hashCode() {
            return id;
        }
    }

    static class Shelf {
        int indexOf(String name) {
            return name.length();
        }
    }

    public static void main(String[] args) {
        List<String> names = new ArrayList<>(Arrays.asList("a", "b", null, "a"));
        System.out.println(names.indexOf("a") + " " + names.lastIndexOf("a"));
        System.out.println(names.indexOf(null) + " " + names.indexOf("z") + " " + names.lastIndexOf("z"));
        List<Object> mixed = new ArrayList<>(Arrays.asList(1, true, 1.0));
        System.out.println(mixed.indexOf(true) + " " + mixed.indexOf(1.0) + " " + mixed.indexOf(1));
        List<Key> keys = new ArrayList<>(Arrays.asList(new Key(3), new Key(1), new Key(1)));
        System.out.println(keys.indexOf(new Key(1)) + " " + keys.lastIndexOf(new Key(1)));
        String text = "banana";
        int code = 97;
        System.out.println(text.indexOf(code) + " " + text.lastIndexOf(code) + " " + text.indexOf(code, 2));
        System.out.println(text.lastIndexOf("an") + " " + text.lastIndexOf('n') + " " + text.lastIndexOf("z"));
        System.out.println(text.lastIndexOf("an", 2) + " " + text.lastIndexOf("an", 3) + " " + text.lastIndexOf("an", -4));
        System.out.println(text.lastIndexOf("", 99) + " " + text.lastIndexOf('b', 0));
        System.out.println(new Shelf().indexOf("four"));
        String[] array = {"x", "y"};
        int[] numbers = {1, 2};
        System.out.println(Arrays.asList(array).indexOf("y") + " " + Arrays.asList(array).size());
        System.out.println(Arrays.asList(numbers).size());
        System.out.println(text.indexOf(-1) + " " + text.lastIndexOf(0x110000) + " " + text.lastIndexOf(code, 4));
        List<Double> doubles = new ArrayList<>(Arrays.asList(0.0, Double.parseDouble("NaN")));
        System.out.println(doubles.indexOf(Double.parseDouble("NaN")) + " " + doubles.indexOf(-0.0));
        List<int[]> arrays = new ArrayList<>(Arrays.asList(new int[] {3}, numbers));
        System.out.println(arrays.indexOf(numbers) + " " + arrays.indexOf(new int[] {1, 2}));
        System.out.println("\uD83D\uDE00a".lastIndexOf("a") + " " + text.lastIndexOf("a", (char) 2));
    }
}
