public class InheritedCalls {
    static class Account {
        private int balance;

        int getBalance() {
            return balance;
        }

        void deposit(int amount) {
            balance = balance + amount;
        }

        static int limit() {
            return 1000;
        }
    }

    static class Savings extends Account {
        int opening = getBalance();

        void multiply(int factor) {
            if (getBalance() < limit()) {
                deposit(getBalance() * factor);
            }
        }
    }
}
