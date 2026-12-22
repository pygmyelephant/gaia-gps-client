# Installing gaiagpsclient

## Linux

In a modern Linux, the requirements are just `python3`, the `pip` module, and `git`. Below are commands for common distros to install these packages and gaiagpsclient itself.

### Ubuntu/Debian

```bash
sudo apt-get install -y python3-pip git
sudo python3 -mpip install git+https://github.com/kk7ds/gaiagpsclient
```

### Fedora/Red Hat

```bash
sudo dnf -y install python3-pip git
sudo python3 -mpip install git+https://github.com/kk7ds/gaiagpsclient
```

## macOS

On a Mac, [Homebrew](https://brew.sh) is required. Install it first with the instructions on [the Homebrew website](https://brew.sh). Once installed, you can install the required packages from it:

```bash
brew install python3 git
sudo python3 -mpip install git+https://github.com/kk7ds/gaiagpsclient
```

## Windows

On Windows, you first need to download Python from [python.org](https://www.python.org/downloads/).

> **Note:** During the install, **be sure** to select *Add Python to PATH*.

Next, you can use `python` and `pip` to install directly from github. [Open the command prompt](https://www.lifewire.com/how-to-open-command-prompt-2618089) and type.

```
python -mpip install https://github.com/kk7ds/gaiagpsclient/archive/master.zip
```

## Validating the install

Copy the `sessionid` cookie from your signed-in Gaia GPS browser session
and replace `SESSION_ID` with the cookie value.

```console
$ gaiagps --sessionid SESSION_ID test
Success!
```

After the test succeeds, see the [CLI guide](cli.md).
