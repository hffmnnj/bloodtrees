class Bloodtrees < Formula
  desc "Create copy-on-write Git worktrees and share build outputs"
  homepage "https://github.com/hffmnnj/bloodtrees"
  version "0.1.0"
  license "MIT"

  on_macos do
    url "https://github.com/hffmnnj/bloodtrees/releases/download/v#{version}/bloodtrees-macos-arm64.tar.gz"
    sha256 "9c287e8fd54adef71de68d6d7ffe2646ce22309e5dae47da7cdb6eed9cae118a"
    depends_on arch: :arm64
    depends_on macos: :sequoia
  end

  on_linux do
    url "https://github.com/hffmnnj/bloodtrees/releases/download/v#{version}/bloodtrees-linux-x64.tar.gz"
    sha256 "89c06595ead658d3eb82db11f33be38a21f4da4c4acfc171e5fd31178fc7256d"
    depends_on arch: :x86_64
  end

  def install
    bin.install "bloodtrees"
    bin.install_symlink "bloodtrees" => "btree"
    doc.install "NOTICES.txt"
  end

  test do
    assert_equal "bloodtrees #{version}", shell_output("#{bin}/btree --version").strip
    system "git", "init", "-q"
    assert_equal shell_output("git worktree list"), shell_output("#{bin}/bloodtrees wt list")
  end
end
