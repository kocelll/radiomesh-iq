#include "storage.hpp"
#include <QDir>
#include <QFileInfo>
#include <QJsonDocument>
#include <QSaveFile>
#include <QLockFile>
#include <QDateTime>
#include <cmath>
QString nativeDataPath(){auto local=qEnvironmentVariable("LOCALAPPDATA");return local.isEmpty()?QDir::homePath()+"/.local/share/radiomesh-iq/native":local+"/RadioMesh IQ/native";}
bool PacketJournal::append(const QJsonObject& record){
    if(!QDir().mkpath(QFileInfo(path_).absolutePath())){error_="Nie można utworzyć katalogu sesji";return false;}
    QLockFile lock(path_+".lock");if(!lock.tryLock(100)){error_="Zapis sesji zajęty przez inny proces";return false;}
    QFile file(path_);if(!file.open(QIODevice::ReadWrite)){error_=file.errorString();return false;}
    auto size=file.size();if(size){file.seek(size-1);if(file.read(1)!="\n"){file.seek(size);file.write("\n");}}
    file.seek(file.size());auto bytes=QJsonDocument(record).toJson(QJsonDocument::Compact)+"\n";
    if(file.write(bytes)!=bytes.size() || !file.flush()){error_=file.errorString();return false;}error_.clear();return true;
}
QList<QJsonObject> PacketJournal::recent(int limit)const{
    QList<QJsonObject> rows;if(limit<=0)return rows;QFile file(path_);if(!file.open(QIODevice::ReadOnly))return rows;
    constexpr qint64 bytes=16*1024*1024;if(file.size()>bytes){file.seek(file.size()-bytes);file.readLine();}
    while(!file.atEnd()){auto line=file.readLine(65537);if(line.size()>65536){while(!line.endsWith('\n') && !file.atEnd())line=file.readLine(65537);continue;}
        QJsonParseError error;auto d=QJsonDocument::fromJson(line,&error);if(error.error==QJsonParseError::NoError && d.isObject()){rows.append(d.object());if(rows.size()>limit)rows.removeFirst();}}
    return rows;
}
QJsonObject NodeStore::read()const{QFile file(path_);if(!file.open(QIODevice::ReadOnly) || file.size()>16*1024*1024)return {};return QJsonDocument::fromJson(file.readAll()).object();}
bool NodeStore::update(const QJsonObject& record){
    error_.clear();
    QString key,proto=record.value("proto").toString();bool mesh=proto=="meshcore";
    if(mesh){if(!record.value("mc_identity_verified").toBool() || !record.value("mc_signature_valid").toBool())return false;key=record.value("mc_pubkey").toString();if(key.size()!=64)return false;}
    else if(proto=="meshtastic"){if(!record.value("payload_decoded").toBool())return false;key=record.value("from").toString();if(key.size()!=9 || !key.startsWith('!'))return false;}
    else if(proto=="lora_aprs" || proto=="aprs_afsk"){key="APRS:"+record.value("from").toString();if(key.size()<6 || key.size()>20)return false;}
    else return false;
    bool gps=record.value("lat").isDouble() && record.value("lon").isDouble();if(gps && (std::abs(record.value("lat").toDouble())>90 || std::abs(record.value("lon").toDouble())>180))return false;
    if(!gps && record.value("mc_name").toString().isEmpty())return false;
    if(!QDir().mkpath(QFileInfo(path_).absolutePath())){error_="Nie można utworzyć katalogu węzłów";return false;}
    QLockFile lock(path_+".lock");if(!lock.tryLock(100)){error_="Baza węzłów zajęta";return false;}
    QFile old(path_);QJsonObject root;if(old.exists()){
        if(!old.open(QIODevice::ReadOnly) || old.size()>16*1024*1024){error_="Nie można odczytać bazy węzłów";return false;}
        QJsonParseError e;auto d=QJsonDocument::fromJson(old.readAll(),&e);if(e.error!=QJsonParseError::NoError || !d.isObject()){error_="Uszkodzona baza węzłów — zachowano oryginał";return false;}root=d.object();old.close();}
    auto node=root.value(key).toObject();auto stamp=record.value("mc_advert_timestamp").toDouble();
    if(mesh && stamp<node.value("mc_advert_timestamp").toDouble())return false;
    node["proto"]=proto;node["last_seen"]=record.value("received_at").toDouble(QDateTime::currentMSecsSinceEpoch()/1000.);
    if(mesh){node["mc_advert_timestamp"]=stamp;node["signature_verified"]=true;}else node["signature_verified"]=false;
    if(!record.value("mc_name").toString().isEmpty())node["mc_name"]=record.value("mc_name");
    if(gps){node["lat"]=record["lat"];node["lon"]=record["lon"];}
    root[key]=node;QSaveFile file(path_);if(!file.open(QIODevice::WriteOnly) || file.write(QJsonDocument(root).toJson())<0 || !file.commit()){error_=file.errorString();return false;}error_.clear();return true;
}
bool StorageWriter::push(QJsonObject packet,bool journal){auto size=std::size_t(QJsonDocument(packet).toJson(QJsonDocument::Compact).size());std::lock_guard lock(mutex_);if(closed_ || queue_.size()>=4096 || size>16*1024*1024-bytes_){error_="Kolejka zapisu pełna — część danych nie została zapisana";return false;}queue_.push_back({std::move(packet),journal,size});bytes_+=size;ready_.notify_one();return true;}
void StorageWriter::close(){std::lock_guard lock(mutex_);closed_=true;ready_.notify_all();}
QString StorageWriter::error(){std::lock_guard lock(mutex_);return error_;}
void StorageWriter::run(){PacketJournal journal(folder_+"/session.jsonl");NodeStore nodes(folder_+"/nodes.json");for(;;){Item item;{std::unique_lock lock(mutex_);ready_.wait(lock,[&]{return closed_ || !queue_.empty();});if(queue_.empty())return;item=std::move(queue_.front());queue_.pop_front();bytes_-=item.bytes;}QString error;if(item.journal && !journal.append(item.packet))error=journal.error();if(nodes.update(item.packet))changed_=true;else if(!nodes.error().isEmpty())error=nodes.error();if(!error.isEmpty()){std::lock_guard lock(mutex_);error_=error;}}}
