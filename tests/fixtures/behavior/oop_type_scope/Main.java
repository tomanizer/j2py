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
        System.out.println(Shape.UNIT.area() + " " + Shape.LIMIT);
        Shape slab = new Shape.Slab(3);
        System.out.println(slab.area() + " " + slab.twice());
        System.out.println(slab.getClass() == Shape.Slab.class ? "same" : "different");
        System.out.println(slab instanceof Shape.Square ? "square" : "other");
        System.out.println(new Shape.Square.Dot().area());
        System.out.println(new Cube().area());
    }
}

class Late {
    int late() {
        return 40;
    }
}

abstract class Shape {
    static final Shape UNIT = new Square(1);
    static final int LIMIT = Square.SIDES + 1;

    abstract int area();

    int twice() {
        return 2 * area();
    }

    static class Slab extends Square {
        Slab(int side) {
            super(side);
        }

        int area() {
            return super.area() + 1;
        }
    }

    static class Square extends Shape {
        static final int SIDES = 4;
        private final int side;

        Square(int side) {
            this.side = side;
        }

        int area() {
            return side * side;
        }

        static class Dot extends Shape {
            int area() {
                return 0;
            }
        }
    }
}

class Cube extends Shape.Square {
    Cube() {
        super(5);
    }
}
