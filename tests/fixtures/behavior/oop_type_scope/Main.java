public class Main {
    static class Early extends Late {
        int early() {
            return late() + 1;
        }
    }

    static class Other {
        static class Base {
            static int shared = 3;

            static int next() {
                return ++shared;
            }

            int kind() {
                return 1;
            }
        }
    }

    static class Base {
        static int shared = 50;

        static int next() {
            return ++shared;
        }

        int kind() {
            return 2;
        }
    }

    static class FromOther extends Other.Base {
        int both() {
            return kind() * 100 + next();
        }
    }

    static class FromHere extends Base {
        int both() {
            return kind() * 100 + next();
        }
    }

    static class Holder extends Other {
        static int made() {
            return new Base().kind();
        }
    }

    static class Left {
        static class Builder {
            static int help() {
                return 7;
            }

            int go() {
                return help();
            }
        }
    }

    static class Right {
        static class Builder {
            static int help() {
                return 8;
            }

            int go() {
                return help();
            }
        }
    }

    public static void main(String[] args) {
        System.out.println(new FromOther().both() + " " + new FromHere().both());
        System.out.println(Other.Base.shared + " " + Base.shared);
        System.out.println(Holder.made());
        System.out.println(new Left.Builder().go() + " " + new Right.Builder().go());
        System.out.println(new Early().early());
        class Local extends Other.Base {
        }
        System.out.println(new Local().kind());
        System.out.println(new Base() { }.kind());
        Object value = new Right.Builder();
        System.out.println(value instanceof Left.Builder ? "left" : "right");
        System.out.println(((Right.Builder) value).go());
    }
}

class Late {
    int late() {
        return 40;
    }
}
