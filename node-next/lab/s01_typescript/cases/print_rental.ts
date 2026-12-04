import { books } from "../src/book.ts";
import { message, rent } from "../src/rental.ts";

const [free, empty] = books;
console.log([rent(free, 0), rent(empty, 0), rent(free, 3)].map(message).join(" / "));
