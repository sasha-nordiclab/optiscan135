# The cask of the Mac application, for the tap sasha-nordiclab/homebrew-optiscan (goes to Casks/optiscan-135.rb):
#   brew install --cask sasha-nordiclab/optiscan/optiscan-135
# packaging/macos/release.sh writes a copy with the version and the checksum of the disk image it made.
cask "optiscan-135" do
  version "0.1.0"
  sha256 "REPLACE_WITH_SHA256_OF_THE_DMG"

  url "https://github.com/sasha-nordiclab/optiscan135/releases/download/v#{version}/OptiScan-135-#{version}-arm64.dmg"
  name "NordicLab OptiScan 135"
  desc "Open driver and film editor for the Plustek OpticFilm 135 scanner"
  homepage "https://github.com/sasha-nordiclab/optiscan135"

  livecheck do
    url :url
    strategy :github_latest
  end

  depends_on arch: :arm64
  depends_on macos: :sonoma

  app "OptiScan 135.app"

  # The application is signed ad hoc, not with an Apple Developer ID, so Gatekeeper would refuse a quarantined copy.
  postflight_steps do
    run "/usr/bin/xattr",
        args:         ["-dr", "com.apple.quarantine", "{{appdir}}/OptiScan 135.app"],
        must_succeed: false
  end

  zap trash: [
    "~/Library/Application Support/OptiScan 135",
    "~/Library/Application Support/OptiScan",
    "~/Library/Logs/OptiScan 135",
  ]

  caveats <<~EOS
    Quit Plustek QuickScan Plus before you connect: only one program can talk to the scanner.
    Your scans are kept in ~/OptiScan (up to 0.2.1 in ~/Documents/OptiScan) and are not removed with the application.
  EOS
end
