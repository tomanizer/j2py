package demo;

public class QualifiedException {
    public static int price(int cents) {
        if (cents < 0) {
            throw new java.lang.IllegalArgumentException("negative price");
        }
        return cents;
    }
}

class NegativePrice extends IllegalArgumentException {}
