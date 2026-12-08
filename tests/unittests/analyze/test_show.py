import json
from collections import namedtuple

import pytest

from cloudinit.analyze import analyze_show
from cloudinit.analyze.show import generate_records


@pytest.fixture
def mock_io(tmp_path):
    """Mock args for configure_io function"""
    infile = tmp_path / "infile"
    outfile = tmp_path / "outfile"
    return namedtuple("MockIO", ["infile", "outfile"])(infile, outfile)


class TestAnalyzeShow:
    """Test analyze_show (and/or helpers) in cloudinit/analyze/__init__.py"""

    def test_empty_logfile(self, mock_io, capsys):
        """Test analyze_show with an empty logfile"""
        mock_io.infile.write_text("")
        with pytest.raises(SystemExit):
            analyze_show("dontcare", mock_io)
        assert capsys.readouterr().err == f"Empty file {mock_io.infile}\n"

    def test_unpaired_events_do_not_traceback(self, tmp_path):
        """Events that never pair with a 'start' are skipped.

        The KVP reporting handler logs 'failed' and 'skip' events, which
        used to raise IndexError on the empty parent stack (LP: #1799511).
        """
        events = [
            {
                "name": "init",
                "event_type": "failed",
                "timestamp": 1.0,
                "level": "ERROR",
                "origin": "cloudinit",
                "description": "init",
            },
            {
                "name": "init",
                "event_type": "skip",
                "timestamp": 2.0,
                "level": "WARNING",
                "origin": "cloudinit",
                "description": "init",
            },
        ]
        args = namedtuple("MockIOShow", ["infile", "outfile", "print_format"])(
            tmp_path / "events.json",
            tmp_path / "outfile",
            "(%n) %d seconds in %I%D",
        )
        args.infile.write_text(json.dumps(events))

        analyze_show("dontcare", args)

        output = args.outfile.read_text()
        assert "Total Time: 0.00000 seconds" in output
        assert "1 boot records analyzed" in output


class TestGenerateRecords:
    """Test generate_records in cloudinit/analyze/show.py"""

    @staticmethod
    def _event(name, event_type, timestamp, **kwargs):
        event = {
            "name": name,
            "event_type": event_type,
            "timestamp": timestamp,
            "level": "INFO",
            "origin": "cloudinit",
            "description": name,
        }
        event.update(kwargs)
        return event

    def test_stage_with_module_records(self):
        """A module start/finish pair is summarised as one record."""
        events = [
            self._event("init-local", "start", 0.0),
            self._event("init-local/net", "start", 0.1),
            self._event("init-local/net", "finish", 0.6, result="SUCCESS"),
            self._event("init-local", "finish", 1.0, result="SUCCESS"),
        ]

        assert generate_records(events) == [
            [
                "Starting stage: init-local",
                "(init-local/net) 00.50000 seconds in |`->init-local/net",
                "Finished stage: (init-local) 01.00000 seconds\n",
                "Total Time: 1.00000 seconds\n",
            ]
        ]

    def test_events_are_processed_in_timestamp_order(self):
        """Records are chronological even when the log order is not."""
        events = [
            self._event("init", "start", 10.0),
            self._event("init/net", "start", 10.5),
            self._event("init/net", "finish", 11.0, result="SUCCESS"),
            self._event("init", "finish", 12.0, result="SUCCESS"),
            self._event("init-local", "start", 1.0),
            self._event("init-local/net", "start", 1.5),
            self._event("init-local/net", "finish", 2.0, result="SUCCESS"),
            self._event("init-local", "finish", 3.0, result="SUCCESS"),
        ]

        assert generate_records(events) == [
            [
                "Starting stage: init-local",
                "(init-local/net) 00.50000 seconds in |`->init-local/net",
                "Finished stage: (init-local) 02.00000 seconds\n",
                "Starting stage: init",
                "(init/net) 00.50000 seconds in |`->init/net",
                "Finished stage: (init) 02.00000 seconds\n",
                "Total Time: 4.00000 seconds\n",
            ]
        ]

    @pytest.mark.parametrize("event_type", ["finish", "failed", "skip"])
    def test_event_without_a_matching_start_is_ignored(self, event_type):
        """An event with no open stage is ignored instead of raising."""
        events = [self._event("init", event_type, 1.0, result="SUCCESS")]

        assert generate_records(events) == [["Total Time: 0.00000 seconds\n"]]

    def test_paired_events_close_the_stream(self):
        """A start/finish pair that ends the stream does not raise."""
        events = [
            self._event("init", "start", 0.0),
            self._event("init", "finish", 1.0, result="SUCCESS"),
        ]

        assert generate_records(events) == [
            [
                "(init) 01.00000 seconds in |`->init",
                "Total Time: 0.00000 seconds\n",
            ]
        ]
