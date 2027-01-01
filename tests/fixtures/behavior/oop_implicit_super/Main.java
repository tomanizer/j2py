public class Main {
    static StringBuilder log = new StringBuilder();

    static int note(String text, int value) {
        log.append(text).append(' ');
        return value;
    }

    static class Base {
        int size = note("base-field", 5);

        Base() {
            note("base-body", 0);
            hook();
        }

        Base(int size) {
            this.size = size;
            hook();
        }

        void hook() {
        }
    }

    static class Implicit extends Base {
        int count;
        int next = note("sub-field", size + 1);

        void hook() {
            count = count + 1;
            next = 99;
        }
    }

    static class Delegating {
        final int value;
        final String log;

        Delegating() {
            this(3);
        }

        Delegating(int value) {
            this.value = value;
            this.log = "int";
        }

        Delegating(String log, int... more) {
            this.value = more.length;
            this.log = log;
        }
    }

    static class Delegate extends Delegating {
        int own = value + 1;
    }

    static class Assigned extends Base {
        int first = -1;
        int count;

        Assigned() {
            this.count = 4;
        }

        void hook() {
            System.out.println("count during super " + count);
        }
    }

    static class Early extends Base {
        int first;
        int late = note("late", 6);
        final int fixed = 8;
        final int negative = -(1 + 2);
        final int derived = fixed * 2;
        final Integer boxed = 5;
        String label = "set";

        void hook() {
            System.out.println(negative + " " + derived + " " + (boxed == null));
            first = late * 100 + fixed * 10 + (label == null ? 1 : 2);
        }
    }

    static class Written extends Base {
        int doubled = size * 2;
        int total;

        Written() {
            total = doubled + size;
        }

        Written(int size) {
            super(size);
            total = doubled + this.size;
        }

        Written(String text) {
            this(text.length());
            total = total + 1;
        }
    }

    public static void main(String[] args) {
        Implicit first = new Implicit();
        System.out.println(log.toString().trim());
        System.out.println(first.size + " " + first.count + " " + first.next);
        Delegate delegate = new Delegate();
        System.out.println(delegate.own + " " + delegate.log);
        int args2 = args.length + 7;
        System.out.println(new Delegating("x", 1, 2) {
            int captured = args2;

            int sum() {
                return captured + 1;
            }
        }.sum());
        System.out.println(new Assigned().count);
        Early early = new Early();
        System.out.println(early.first + " " + early.late + " " + early.label);
        System.out.println(new Written().total);
        System.out.println(new Written(7).total);
        System.out.println(new Written("four").total);
        Base anonymous = new Base(8) {
            int extra = 1;
        };
        System.out.println(anonymous.size);
    }
}
