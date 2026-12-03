#pragma once
#include <QFile>
#include <QJsonObject>
#include <QList>
#include <QThread>
#include <mutex>
#include <condition_variable>
#include <deque>
#include <atomic>
QString nativeDataPath();
class PacketJournal{
public:
    explicit PacketJournal(QString path):path_(std::move(path)){}
    bool append(const QJsonObject& record);
    QList<QJsonObject> recent(int limit=10000)const;
    QString error()const{return error_;}
    QString path()const{return path_;}
private:QString path_,error_;
};
class StorageWriter final:public QThread{
public:
    explicit StorageWriter(QString folder,QObject* parent=nullptr):QThread(parent),folder_(std::move(folder)){start();}
    ~StorageWriter()override{close();wait();}
    bool push(QJsonObject packet,bool journal=true);
    void close();
    bool nodesChanged(){return changed_.exchange(false);}
    QString error();
protected:void run()override;
private:
    struct Item{QJsonObject packet;bool journal;std::size_t bytes;};
    QString folder_,error_;std::mutex mutex_;std::condition_variable ready_;std::deque<Item> queue_;std::size_t bytes_=0;bool closed_=false;std::atomic<bool> changed_{false};
};
class NodeStore{
public:
    explicit NodeStore(QString path):path_(std::move(path)){}
    bool update(const QJsonObject& record);
    QJsonObject read()const;
    QString error()const{return error_;}
private:QString path_,error_;
};
