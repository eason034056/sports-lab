import type { ReactElement } from "react";

import type { LoadProblem } from "../lib/load-public";
import { bookMargin, marketPrice, noVigOver } from "../lib/no-vig";
import { formatAmericanOdds } from "../lib/odds";
import type { BookQuote } from "../lib/schema";

function percent(share: number | null | undefined): string {
  return share === null || share === undefined ? "—" : `${Math.round(share * 100)}%`;
}

export function EventPrices({
  line,
  books,
  problem,
  titleId,
}: {
  line: number | null;
  books: readonly BookQuote[];
  problem: LoadProblem | null;
  titleId: string;
}): ReactElement {
  return (
    <>
      <div className="event-section-head">
        <h2 id={titleId}>Sportsbook prices</h2>
        {line !== null && books.length > 0 ? (
          <p className="consensus">
            No-vig consensus over {line.toFixed(1)} <b>{percent(marketPrice(books, line)?.over)}</b>
          </p>
        ) : null}
      </div>
      {line !== null && books.length > 0 ? (
        <PriceTable books={books} />
      ) : (
        <p className="event-note">
          {problem === "unreachable" || problem === "invalid"
            ? "The sportsbook prices didn't load. Reload the page to try again."
            : "No sportsbook prices posted yet."}
        </p>
      )}
    </>
  );
}

function PriceTable({ books }: { books: readonly BookQuote[] }): ReactElement {
  return (
    <table className="price-table">
      <thead>
        <tr>
          <th scope="col">Book</th>
          <th scope="col">Line</th>
          <th scope="col">Over</th>
          <th scope="col">Under</th>
          <th scope="col">
            Fair <span>over</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {books.map((book, index) => {
          const margin = bookMargin(book);
          return (
            <tr key={`${book.bookmaker}-${index}`}>
              <th scope="row">
                {book.bookmaker}
                {margin === null ? null : <span>{`vig ${(margin * 100).toFixed(1)}%`}</span>}
              </th>
              <td>{book.line === null ? "—" : book.line.toFixed(1)}</td>
              <td>{formatAmericanOdds(book.over_odds)}</td>
              <td>{formatAmericanOdds(book.under_odds)}</td>
              <td className="price-fair">{percent(noVigOver(book))}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
