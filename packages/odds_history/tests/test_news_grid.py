"""The news grid: two prices for each hourly injury report before a game."""

import gzip
import json
from datetime import UTC, datetime, timedelta

import httpx
from conftest import KEY, parse
from odds_history.events import Event
from odds_history.points import news_points, offset_points

NEWS = ["--news-grid", "--max-credits", "100000"]


def news_files(tmp_path):
    return sorted((tmp_path / "basketball_nba").rglob("N-*.json.gz"))


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def event(*when):
    return Event("evt", datetime(*when, tzinfo=UTC))


def test_six_reports_have_a_price_before_and_after():
    # An hourly report of 2023-24 is public 30 to 31 minutes after the full hour.
    for minute in range(60):
        tip = event(2024, 1, 16, 0, minute)
        points = news_points(tip)
        times = [p.at for p in points]
        assert times == sorted(set(times))
        assert all(t < tip.commence_time and t.second == 0 for t in times)
        before = {t for t in times if t.minute == 25}
        after = {t for t in times if t.minute == 40}
        assert len(after) == 6
        assert {t - timedelta(minutes=15) for t in after} <= before
        # A last price before tip shows what followed the last report. It has no pair.
        alone = before - {t - timedelta(minutes=15) for t in after}
        assert len(alone) == (1 if 25 < minute <= 40 else 0)
        # No report closer to tip is left out.
        assert max(after) + timedelta(hours=1) >= tip.commence_time


def test_a_price_at_tip_is_not_asked_for():
    assert news_points(event(2024, 1, 16, 0, 40))[-1].at == datetime(2024, 1, 16, 0, 25, tzinfo=UTC)
    assert news_points(event(2024, 1, 16, 0, 41))[-1].at == datetime(2024, 1, 16, 0, 40, tzinfo=UTC)


def test_labels_are_unique_and_name_the_time():
    labels = [p.label for p in news_points(event(2024, 1, 16, 0, 10))]
    assert labels[0] == "N-20240115T1825Z"
    assert labels[-1] == "N-20240115T2340Z"
    assert len(set(labels)) == 12


def test_the_four_old_points_stay_the_same():
    tip = event(2024, 1, 16, 0, 10)
    points = offset_points(tip)
    assert [p.label for p in points] == ["T-12h", "T-6h", "T-3h", "T-1h"]
    assert [p.offset_hours for p in points] == [12, 6, 3, 1]
    assert [tip.commence_time - p.at for p in points] == [timedelta(hours=h) for h in (12, 6, 3, 1)]


def test_news_grid_saves_compressed_files(run_cli, fake, tmp_path, window):
    code, out, err = run_cli(*window, *NEWS)
    assert code == 0, err
    saved = news_files(tmp_path)
    assert len(saved) == 25  # 12 and 13
    assert not list((tmp_path / "basketball_nba").rglob("T-*"))
    assert {parse(c[1]["date"]).minute for c in fake.odds_calls} == {25, 40}
    one = read(saved[0])
    assert one["point"] == saved[0].name.removesuffix(".json.gz")
    assert one["offset_hours"] is None
    assert one["requested_date"] in {c[1]["date"] for c in fake.odds_calls}
    assert one["visible_time"] == one["body"]["timestamp"]
    assert KEY.encode() not in gzip.decompress(saved[0].read_bytes())


def test_a_second_run_asks_for_nothing(run_cli, fake, window):
    run_cli(*window, *NEWS)
    before = len(fake.calls)
    code, out, _ = run_cli(*window, *NEWS)
    assert code == 0
    assert len(fake.calls) == before
    assert "skipped 25" in out


def test_a_broken_file_is_downloaded_again(run_cli, fake, tmp_path, window):
    run_cli(*window, *NEWS)
    bad = news_files(tmp_path)
    bad[0].write_bytes(b"not gzip")
    bad[1].write_bytes(bad[1].read_bytes()[:-20])
    before = len(fake.odds_calls)
    run_cli(*window, *NEWS)
    assert len(fake.odds_calls) == before + 2
    assert read(bad[0]) and read(bad[1])


def test_the_dry_run_counts_the_news_grid(run_cli, fake, window):
    code, out, _ = run_cli(*window, "--news-grid", "--dry-run", "--limit-games", "10")
    assert code == 0
    assert fake.calls == []
    assert "130 snapshots left to fetch, ~13,000 credits" in out
    assert "13 snapshots per game = 1300 credits per game" in out
    run_cli(*window, *NEWS, "--limit-games", "1")
    _, out, _ = run_cli(*window, "--news-grid", "--dry-run", "--limit-games", "1")
    assert " 0 snapshots left to fetch, ~0 credits" in out


def test_progress_is_printed(run_cli, fake, window, monkeypatch):
    monkeypatch.setattr("odds_history.downloader.PROGRESS_EVERY", 5)
    _, out, _ = run_cli(*window, *NEWS)
    assert out.count("2024-25: saved ") == 5
    assert "2024-25: saved 20 files, game 2 of 2" in out


def test_a_reply_that_cannot_be_read_is_asked_for_again(fake, run_cli, tmp_path, window):
    broken = []

    def handle(request):
        if request.url.path.endswith("/odds") and not broken:
            broken.append(1)
            return httpx.Response(200, headers={"content-encoding": "gzip"}, content=b"not gzip")
        return fake._handle(request)

    code, _, err = run_cli(*window, *NEWS, transport=httpx.MockTransport(handle))
    assert code == 0, err
    assert len(news_files(tmp_path)) == 25


def test_the_credit_cap_stops_the_news_grid(run_cli, fake, tmp_path, window):
    code, _, err = run_cli(*window, "--news-grid", "--max-credits", "350")
    assert code == 3
    assert "STOPPED by credit guard" in err
    assert len(news_files(tmp_path)) == 3


def test_the_importer_does_not_read_news_files(run_cli, tmp_path, window):
    from odds_history.importer import import_snapshots

    run_cli(*window, "--max-credits", "100000")
    without = len(import_snapshots(str(tmp_path)).snapshots)
    run_cli(*window, *NEWS)
    assert len(import_snapshots(str(tmp_path)).snapshots) == without == 8


def test_future_and_too_early_points_are_not_bought(run_cli, fake, window):
    now = fake.games[0][1] - timedelta(hours=3)
    code, out, _ = run_cli(*window, *NEWS, now=now)
    assert code == 0
    assert all(parse(c[1]["date"]) <= now for c in fake.odds_calls)
    assert "in the future" in out and " 0 in the future" not in out
