public class Main {
    static int seen = -1;
    private final String group;
    private final int size;

    Main(int number) {
        this(number, null);
    }

    Main(int number, String owner) {
        group = owner == null ? "none" : owner;
        size = number;
    }

    static class Early {
        final int size;

        Early(int number) {
            look();
            size = number;
        }

        void look() {
            seen = size;
        }
    }

    public static void main(String[] args) {
        Main first = new Main(3);
        System.out.println(first.group);
        System.out.println(first.size);
        System.out.println(new Main(4, "team").group);
        System.out.println(new Main(5, null).group);
        System.out.println(new Early(7).size);
        System.out.println(seen);
    }
}
